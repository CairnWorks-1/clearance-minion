"""A scripted OpenAI-compatible server used only by the test-suite.

It lets the tests drive the real OpenMinion runtime end to end without a
model: each request is answered by a ``responder`` callback, and every request
body is kept so tests can assert on what OpenMinion sent. It is a test double;
the demo and the receipts in ``receipts/`` come from a real local model.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

Responder = Callable[[dict[str, Any]], dict[str, Any]]


def chat_reply(content: str = "", tool_calls: list[dict] | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = [
            {
                "id": f"call_{time.time_ns()}_{i}",
                "type": "function",
                "function": {"name": c["name"], "arguments": json.dumps(c.get("arguments", {}))},
            }
            for i, c in enumerate(tool_calls)
        ]
    return {
        "id": f"chatcmpl-{time.time_ns()}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": "fake-model",
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


class FakeLLM:
    def __init__(self, responder: Responder) -> None:
        self.responder = responder
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # silence
                return

            def do_GET(self) -> None:  # /v1/models
                body = json.dumps({"object": "list", "data": [{"id": "fake-model", "object": "model"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append(payload)
                reply = outer.responder(payload)
                if payload.get("stream"):
                    self._stream(reply)
                    return
                body = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _stream(self, reply: dict[str, Any]) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                msg = reply["choices"][0]["message"]
                delta: dict[str, Any] = {"role": "assistant", "content": msg.get("content", "")}
                if msg.get("tool_calls"):
                    delta["tool_calls"] = [dict(tc, index=i) for i, tc in enumerate(msg["tool_calls"])]
                chunk = {
                    "id": reply["id"],
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": reply["choices"][0]["finish_reason"]}],
                    "usage": reply.get("usage"),
                }
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def __enter__(self) -> "FakeLLM":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()


def _default_for(schema: dict[str, Any], defs: dict[str, Any]) -> Any:
    if "$ref" in schema:
        return _default_for(defs.get(schema["$ref"].split("/")[-1], {}), defs)
    if "default" in schema:
        return schema["default"]
    if "enum" in schema:
        return schema["enum"][0]
    if "anyOf" in schema:
        return _default_for(schema["anyOf"][0], defs)
    kind = schema.get("type")
    if kind == "object":
        props = schema.get("properties", {})
        return {k: _default_for(v, defs) for k, v in props.items() if k in schema.get("required", [])}
    return {"string": "ok", "boolean": False, "integer": 0, "number": 0.5, "array": []}.get(kind, None)


# Internal runtime schemas get answers that let the turn close normally.
INTERNAL_OVERRIDES: dict[str, dict[str, Any]] = {
    "ClosureJudgment": {"satisfied": True, "next_action": "close", "reason": "done"},
    "FinalizationStatus": {"status": "final_answer", "reasoning": "done"},
    "FreshnessContract": {"answer_mode": "local_only", "time_sensitive": False},
    "UserMessageCandidateReport": {"items": []},
    "SuccessMemoryReport": {"items": []},
}


def submit_output_args(payload: dict[str, Any]) -> dict[str, Any] | None:
    for tool in payload.get("tools", []):
        fn = tool.get("function", {})
        if fn.get("name") == "submit_output":
            params = fn.get("parameters", {})
            args = _default_for(params, params.get("$defs", {})) or {}
            args.update(INTERNAL_OVERRIDES.get(params.get("title", ""), {}))
            return args
    return None


def scripted(tool_calls: list[dict[str, Any]], final_text: str) -> Responder:
    """Answer internal ``submit_output`` calls generically, make the listed
    application tool calls once each (in order), then reply ``final_text``."""

    def respond(payload: dict[str, Any]) -> dict[str, Any]:
        internal = submit_output_args(payload)
        if internal is not None and set(internal) == {"final_answer"}:
            internal["final_answer"] = final_text  # closure "final answer repair"
        if internal is not None:
            return chat_reply("", [{"name": "submit_output", "arguments": internal}])
        offered = {t["function"]["name"] for t in payload.get("tools", [])}
        done = {
            tc["function"]["name"]
            for m in payload.get("messages", [])
            for tc in (m.get("tool_calls") or [])
        }
        for call in tool_calls:
            if call["name"] in offered and call["name"] not in done:
                return chat_reply("", [call])
        return chat_reply(final_text)

    return respond
