#!/usr/bin/env python3
"""Record real terminal runs into an asciinema-style cast file.

Each scene is either a caption card or a real command run in a pseudo-terminal.
Output bytes are stored with their real timestamps; nothing is edited. When a
command prints the approval prompt, the recorder types the scripted answer and
the cast marks that keystroke as coming from the recording script.

    python scripts/record_demo.py scenes.json docs/demo/demo.cast
"""

from __future__ import annotations

import json
import os
import pty
import re
import select
import subprocess
import sys
import time


def run_scene(cmd: str, answers: list[list[str]], cwd: str, events: list, t0: float, env: dict) -> int:
    events.append([round(time.time() - t0, 3), "o", f"$ {cmd}\r\n"])
    master, slave = pty.openpty()
    proc = subprocess.Popen(cmd, shell=True, cwd=cwd, stdin=slave, stdout=slave, stderr=slave, env=env, close_fds=True)
    os.close(slave)
    pending = [(re.compile(p), a) for p, a in answers]
    buf = ""
    while True:
        ready, _, _ = select.select([master], [], [], 0.2)
        if ready:
            try:
                data = os.read(master, 4096)
            except OSError:
                data = b""
            if not data:
                break
            text = data.decode("utf-8", errors="replace")
            events.append([round(time.time() - t0, 3), "o", text])
            buf = (buf + text)[-2000:]
            for i, (pattern, answer) in enumerate(pending):
                if pattern.search(buf):
                    time.sleep(1.2)
                    events.append([round(time.time() - t0, 3), "i", answer])
                    os.write(master, (answer + "\n").encode())
                    pending.pop(i)
                    buf = ""
                    break
        elif proc.poll() is not None:
            # drain whatever is left
            try:
                while True:
                    data = os.read(master, 4096)
                    if not data:
                        break
                    events.append([round(time.time() - t0, 3), "o", data.decode("utf-8", errors="replace")])
            except OSError:
                pass
            break
    os.close(master)
    code = proc.wait()
    events.append([round(time.time() - t0, 3), "o", "\r\n"])
    return code


def main() -> int:
    scenes_path, out_path = sys.argv[1], sys.argv[2]
    scenes = json.load(open(scenes_path))
    # "cwd" is relative to the scenes file, so the file holds no host paths.
    cwd = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(scenes_path)), scenes.get("cwd", ".")))
    env = {**os.environ, "NO_COLOR": "1", "PY_COLORS": "0", "TERM": "dumb", "COLUMNS": "110", "PYTHONUNBUFFERED": "1"}
    events: list = []
    t0 = time.time()
    for scene in scenes["scenes"]:
        if "caption" in scene:
            events.append([round(time.time() - t0, 3), "caption", scene["caption"]])
        if "cmd" in scene:
            code = run_scene(scene["cmd"], scene.get("answers", []), cwd, events, t0, env)
            events.append([round(time.time() - t0, 3), "exit", str(code)])
        if "pause" in scene:
            time.sleep(scene["pause"])
    header = {"version": 2, "width": 110, "height": 32, "timestamp": int(t0), "title": scenes.get("title", "")}
    with open(out_path, "w") as fh:
        fh.write(json.dumps(header) + "\n")
        for ev in events:
            fh.write(json.dumps(ev) + "\n")
    print(f"recorded {len(events)} events, {events[-1][0]:.0f}s -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
