#!/usr/bin/env python3
"""Log every request OpenMinion sends to an OpenAI-compatible endpoint.

Run it between OpenMinion and the model server, then point Clearance at it:

    python scripts/wiretap.py --listen 8086 --upstream http://127.0.0.1:8085 --log wiretap.jsonl
    clearance check examples/linkcard --base-url http://127.0.0.1:8086/v1

Each JSON line records what the call was for (the ``submit_output`` schema
title for OpenMinion's internal structured calls, otherwise ``chat``), the
message count, prompt size, tool choice, latency, token usage reported by the
server, and the first part of the model's reply. This is how the per-turn call
counts in BUILDING_BLOCKS_TESTED.md were measured.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()


def purpose_of(payload: dict) -> str:
    for tool in payload.get("tools", []) or []:
        fn = tool.get("function", {})
        if fn.get("name") == "submit_output":
            return str(fn.get("parameters", {}).get("title") or "submit_output")
    names = [t.get("function", {}).get("name") for t in payload.get("tools", []) or []]
    return "chat+tools:" + ",".join(n for n in names if n) if names else "chat"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen", type=int, default=8086)
    ap.add_argument("--upstream", default="http://127.0.0.1:8085")
    ap.add_argument("--log", default="wiretap.jsonl")
    args = ap.parse_args()
    seq = {"n": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            return

        def _forward(self, body: bytes | None):
            req = urllib.request.Request(
                args.upstream + self.path,
                data=body,
                method=self.command,
                headers={"Content-Type": self.headers.get("Content-Type", "application/json")},
            )
            try:
                with urllib.request.urlopen(req, timeout=1800) as resp:
                    return resp.status, resp.read(), resp.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as exc:
                return exc.code, exc.read(), "application/json"

        def do_GET(self):
            status, data, ctype = self._forward(None)
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            try:
                payload = json.loads(body or b"{}")
            except ValueError:
                payload = {}
            t0 = time.time()
            status, data, ctype = self._forward(body)
            dt = time.time() - t0
            reply = ""
            usage = {}
            try:
                parsed = json.loads(data)
                msg = parsed["choices"][0]["message"]
                reply = msg.get("content") or json.dumps(msg.get("tool_calls"))
                usage = parsed.get("usage", {})
            except (ValueError, KeyError, IndexError, TypeError):
                reply = data[:300].decode("utf-8", errors="replace")
            with LOCK:
                seq["n"] += 1
                record = {
                    "n": seq["n"],
                    "at": round(t0, 3),
                    "purpose": purpose_of(payload),
                    "messages": len(payload.get("messages", [])),
                    "system_messages": sum(1 for m in payload.get("messages", []) if m.get("role") == "system"),
                    "prompt_chars": len(json.dumps(payload.get("messages", []))) + len(json.dumps(payload.get("tools", []))),
                    "tool_choice": payload.get("tool_choice") if not isinstance(payload.get("tool_choice"), dict) else payload["tool_choice"].get("function", {}).get("name"),
                    "status": status,
                    "seconds": round(dt, 2),
                    "prompt_tokens": usage.get("prompt_tokens"),
                    "completion_tokens": usage.get("completion_tokens"),
                    "reply": (reply or "")[:600],
                }
                with open(args.log, "a") as fh:
                    fh.write(json.dumps(record) + "\n")
                print(f"#{record['n']:>3} {record['purpose'][:40]:<40} {record['prompt_tokens'] or '?':>6} tok  {dt:6.1f}s  status={status}", flush=True)
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", args.listen), Handler)
    print(f"wiretap on http://127.0.0.1:{args.listen} -> {args.upstream}, logging to {args.log}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
