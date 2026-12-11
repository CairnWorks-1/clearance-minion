"""An in-process compatibility shim between OpenMinion and a local OpenAI-compatible server.

OpenMinion 0.1.26 sends two things that llama.cpp (and some Ollama chat
templates) do not handle the way OpenMinion expects:

1. **Several ``system`` messages in one request.** Strict chat templates such
   as Qwen3.5's raise "System message must be at the beginning". The shim
   merges the leading system messages into one and turns any later system
   message into a ``user`` note.
2. **Named ``tool_choice``** (``{"type": "function", "function": {"name": ...}}``)
   for OpenMinion's internal structured calls (``submit_output``). llama.cpp
   treats that form like ``auto``, so a small model answers in prose and the
   closure judge fails. The shim sends the equivalent OpenAI request instead:
   only the named tool, with ``tool_choice: "required"``.

3. **An optional closure-judge field that can only be invented.** The judge
   schema offers ``memory_use_refs`` even when the turn used no memory; a small
   model fills it in, and OpenMinion fails the whole turn. The shim removes that
   property from the offered schema.

4. **No sampling temperature.** ``providers.<name>.temperature`` (0.2 after
   setup) is not sent with the request, so the server's own default (0.8 for
   llama.cpp) applies. The shim adds the configured value when the request has
   none.

It also records one line per model call (what it was for, tokens, latency) so
Clearance's receipts can show how many calls each agent turn really made.
Disable it with ``clearance check --no-shim`` to reproduce the failures.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class CallRecord:
    n: int
    at: float
    purpose: str
    prompt_tokens: int | None
    completion_tokens: int | None
    seconds: float
    status: int
    fixes: list[str]
    reply: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def purpose_of(payload: dict[str, Any]) -> str:
    for tool in payload.get("tools") or []:
        fn = tool.get("function", {})
        if fn.get("name") == "submit_output":
            return str(fn.get("parameters", {}).get("title") or "submit_output")
    names = [t.get("function", {}).get("name") for t in payload.get("tools") or []]
    names = [n for n in names if n]
    return f"tools:{','.join(names)}" if names else "chat"


def fix_payload(payload: dict[str, Any], temperature: float | None = None) -> list[str]:
    """Rewrite ``payload`` in place; return the names of the fixes applied."""

    fixes: list[str] = []
    if temperature is not None and "temperature" not in payload and "messages" in payload:
        payload["temperature"] = temperature
        fixes.append("temperature-from-config")
    messages = payload.get("messages") or []
    leading: list[str] = []
    i = 0
    while i < len(messages) and messages[i].get("role") == "system":
        content = messages[i].get("content")
        leading.append(content if isinstance(content, str) else json.dumps(content))
        i += 1
    rest = []
    for m in messages[i:]:
        if m.get("role") == "system":
            content = m.get("content")
            text = content if isinstance(content, str) else json.dumps(content)
            rest.append({"role": "user", "content": f"[system note]\n{text}"})
            fixes.append("late-system-to-user")
        else:
            rest.append(m)
    if len(leading) > 1:
        fixes.append(f"merged-{len(leading)}-system")
    if leading:
        payload["messages"] = [{"role": "system", "content": "\n\n".join(leading)}] + rest
    elif fixes:
        payload["messages"] = rest

    # The closure judge is offered ``memory_use_refs``. When the turn used no
    # memory, any reference the model fills in is invented, and OpenMinion then
    # fails the whole turn ("judge memory use references unavailable memory").
    for tool in payload.get("tools") or []:
        params = (tool.get("function") or {}).get("parameters") or {}
        if params.get("title") == "ClosureJudgment" and "memory_use_refs" in (params.get("properties") or {}):
            params["properties"].pop("memory_use_refs")
            if "memory_use_refs" in (params.get("required") or []):
                params["required"].remove("memory_use_refs")
            fixes.append("closure-schema-drop-memory-refs")

    choice = payload.get("tool_choice")
    if isinstance(choice, dict) and choice.get("type") == "function":
        name = (choice.get("function") or {}).get("name")
        tools = [t for t in payload.get("tools") or [] if (t.get("function") or {}).get("name") == name]
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "required"
            fixes.append("named-tool-choice-to-required")
    return fixes


class Shim:
    def __init__(self, upstream: str, log_path: str | None = None, temperature: float | None = None) -> None:
        self.upstream = upstream.rstrip("/")
        self.temperature = temperature
        self.log_path = log_path
        self.calls: list[CallRecord] = []
        self._lock = threading.Lock()
        shim = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                return

            def _send(self, status: int, data: bytes, ctype: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _forward(self, body: bytes | None) -> tuple[int, bytes, str]:
                path = self.path[3:] if self.path.startswith("/v1") else self.path
                req = urllib.request.Request(
                    shim.upstream + path,
                    data=body,
                    method=self.command,
                    headers={"Content-Type": "application/json", "Authorization": self.headers.get("Authorization", "")},
                )
                try:
                    with urllib.request.urlopen(req, timeout=3600) as resp:
                        return resp.status, resp.read(), resp.headers.get("Content-Type", "application/json")
                except urllib.error.HTTPError as exc:
                    return exc.code, exc.read(), "application/json"
                except (urllib.error.URLError, TimeoutError) as exc:
                    msg = json.dumps({"error": {"message": f"shim could not reach upstream: {exc}"}}).encode()
                    return 502, msg, "application/json"

            def do_GET(self) -> None:
                self._send(*self._forward(None))

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                try:
                    payload = json.loads(raw or b"{}")
                except ValueError:
                    payload = None
                fixes: list[str] = []
                purpose = "unknown"
                if isinstance(payload, dict):
                    purpose = purpose_of(payload)
                    fixes = fix_payload(payload, shim.temperature)
                    raw = json.dumps(payload).encode()
                t0 = time.time()
                status, data, ctype = self._forward(raw)
                usage: dict[str, Any] = {}
                reply = ""
                try:
                    parsed = json.loads(data)
                    usage = parsed.get("usage") or {}
                    msg = parsed["choices"][0]["message"]
                    reply = msg.get("content") or json.dumps(msg.get("tool_calls"))
                except (ValueError, AttributeError, KeyError, IndexError, TypeError):
                    reply = data[:200].decode("utf-8", errors="replace")
                with shim._lock:
                    rec = CallRecord(
                        n=len(shim.calls) + 1,
                        at=round(t0, 3),
                        purpose=purpose,
                        prompt_tokens=usage.get("prompt_tokens"),
                        completion_tokens=usage.get("completion_tokens"),
                        seconds=round(time.time() - t0, 2),
                        status=status,
                        fixes=fixes,
                        reply=(reply or "")[:400],
                    )
                    shim.calls.append(rec)
                    dump = os.environ.get("CLEARANCE_SHIM_DUMP")
                    if dump and isinstance(payload, dict):  # debugging aid: full request/response
                        os.makedirs(dump, exist_ok=True)
                        with open(os.path.join(dump, f"{rec.n:03d}-{purpose[:40]}.json"), "w", encoding="utf-8") as fh:
                            json.dump({"request": payload, "response": data.decode("utf-8", "replace")}, fh, indent=1)
                    if shim.log_path:
                        with open(shim.log_path, "a", encoding="utf-8") as fh:
                            fh.write(json.dumps(rec.as_dict()) + "\n")
                self._send(status, data, ctype)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def calls_between(self, start: float, end: float) -> list[CallRecord]:
        with self._lock:
            return [c for c in self.calls if start <= c.at < end]

    def start(self) -> "Shim":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
