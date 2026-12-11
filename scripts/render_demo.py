#!/usr/bin/env python3
"""Render a recorded cast (scripts/record_demo.py) to an MP4 with captions.

Output is shown exactly as recorded. The only timeline edit is that idle gaps
longer than ``--max-gap`` seconds (the local CPU model thinking) are shortened,
and every shortened gap is announced on screen with its real length. The
``[  12.3s]`` stamps printed by Clearance are real elapsed times.

    python scripts/render_demo.py docs/demo/demo.cast docs/demo/clearance-demo.mp4
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess

from PIL import Image, ImageDraw, ImageFont

W, H = 1280, 720
FPS = 12
BG = (22, 24, 29)
FG = (220, 223, 228)
DIM = (130, 136, 148)
ACCENT = (110, 190, 255)
GOOD = (130, 210, 140)
WARN = (240, 190, 90)
BAD = (240, 120, 110)
BAR = (34, 37, 44)
CAPTION_BG = (12, 74, 110)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
SANS_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class Screen:
    def __init__(self, cols: int) -> None:
        self.cols = cols
        self.lines: list[str] = [""]

    def feed(self, text: str) -> None:
        text = ANSI.sub("", text)
        for ch in text:
            if ch == "\n":
                self.lines.append("")
            elif ch == "\r":
                continue  # pty turns \n into \r\n; we never redraw lines
            elif ch == "\b":
                self.lines[-1] = self.lines[-1][:-1]
            elif ch == "\t":
                self.lines[-1] += "    "
            elif ch.isprintable():
                if len(self.lines[-1]) >= self.cols:
                    self.lines.append("  ")
                self.lines[-1] += ch


def color_for(line: str) -> tuple[int, int, int]:
    low = line.lower()
    if line.startswith("$ "):
        return ACCENT
    if "blocked" in low or "rejected" in low or "failed" in low or "error" in low:
        return BAD
    if "verified" in low or "passed" in low or "wrote " in low or "approved" in low or "clear to ship" in low:
        return GOOD
    if "approval" in low or "allow once" in low or "review" in low or "+--" in line or line.startswith("  |"):
        return WARN
    return FG


def caption_hold(text: str) -> float:
    """Seconds a caption stays up before the recording continues (reading time)."""

    return max(3.5, min(9.0, len(text.split()) / 3.2))


def build_timeline(events: list, max_gap: float, gap_to: float, speedups: dict[str, float] | None = None):
    """Map recorded times to video times.

    Three edits only, each announced on screen: idle gaps longer than
    ``max_gap`` are shortened; commands named in ``speedups`` play faster
    (time-lapse); and the picture is held still after each caption long
    enough to read it. Output is never reordered or changed.

    Returns (video_time, event, skipped_real_seconds, speed_label) tuples.
    """

    speedups = speedups or {}
    out = []
    vt = 0.0
    last = 0.0
    hold = 0.0
    factor, label = 1.0, ""
    for ev in events:
        t = float(ev[0])
        gap = t - last
        skipped = None
        if ev[1] == "caption":
            gap = min(gap, 8.0)  # a scripted reading pause, not waiting: keep it
        elif gap > max_gap:
            skipped = gap
            gap = gap_to
        elif factor > 1:
            gap /= factor
        vt += max(gap, hold)
        hold = 0.0
        last = t
        if ev[1] == "o" and ev[2].startswith("$ "):
            for key, f in speedups.items():
                if key in ev[2]:
                    factor, label = f, f">> time-lapse: this command is shown at {f:g}x speed"
        out.append((vt, ev, skipped, label))
        if ev[1] == "exit":
            factor, label = 1.0, ""
        if ev[1] == "caption":
            hold = caption_hold(ev[2])
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cast")
    ap.add_argument("mp4")
    ap.add_argument("--max-gap", type=float, default=5.0)
    ap.add_argument("--gap-to", type=float, default=4.0)
    ap.add_argument("--title", default="Clearance: license clearance agent on OpenMinion 0.1")
    ap.add_argument("--subtitle", default="real runs, local Qwen3.5-2B on CPU via llama.cpp")
    ap.add_argument("--tail", type=float, default=4.0, help="seconds to hold the last frame")
    ap.add_argument("--speedup", action="append", default=[], metavar="TEXT=FACTOR",
                    help="play commands containing TEXT at FACTOR speed (announced on screen)")
    args = ap.parse_args()
    speedups = {k: float(v) for k, v in (item.rsplit("=", 1) for item in args.speedup)}

    lines = open(args.cast).read().splitlines()
    header = json.loads(lines[0])
    events = [json.loads(line) for line in lines[1:]]
    timeline = build_timeline(events, args.max_gap, args.gap_to, speedups)
    total = timeline[-1][0] + args.tail

    mono = ImageFont.truetype(FONT, 17)
    mono_bold = ImageFont.truetype(FONT_BOLD, 17)
    sans = ImageFont.truetype(SANS, 21)
    sans_b = ImageFont.truetype(SANS_BOLD, 24)
    small = ImageFont.truetype(SANS, 16)
    char_w = mono.getbbox("M")[2]
    line_h = 22
    term_top, term_bottom = 70, H - 112
    rows = (term_bottom - term_top - 12) // line_h
    cols = min(header.get("width", 110), (W - 40) // char_w)

    screen = Screen(cols)
    lapse = ""
    caption = ""
    banner = ""
    banner_until = -1.0
    idx = 0

    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
         "-preset", "medium", "-movflags", "+faststart", args.mp4],
        stdin=subprocess.PIPE,
    )
    frames = int(total * FPS) + 1
    for f in range(frames):
        now = f / FPS
        while idx < len(timeline) and timeline[idx][0] <= now:
            vt, ev, skipped, speed_label = timeline[idx]
            lapse = speed_label
            if skipped:
                mins, secs = divmod(int(round(skipped)), 60)
                real = f"{mins}m {secs:02d}s" if mins else f"{secs}s"
                banner = f">> fast-forward: {real} of real waiting cut to {args.gap_to:.1f}s"
                banner_until = vt + 2.2
            kind = ev[1]
            if kind == "o":
                screen.feed(ev[2])
            elif kind == "i":
                # the keystroke itself arrives as output (the pty echoes it)
                banner = "approval answered 'y' by the recording script (stands in for the operator)"
                banner_until = vt + 3.0
            elif kind == "caption":
                caption = ev[2]
            idx += 1

        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, W, 56], fill=BAR)
        d.text((20, 9), args.title, font=sans_b, fill=FG)
        d.text((20, 36), args.subtitle, font=small, fill=DIM)
        for i, c in enumerate([(240, 110, 100), (240, 190, 90), (120, 200, 120)]):
            d.ellipse([W - 90 + i * 24, 22, W - 76 + i * 24, 36], fill=c)

        shown = screen.lines[-rows:]
        y = term_top + 6
        for line in shown:
            font = mono_bold if line.startswith("$ ") else mono
            d.text((20, y), line, font=font, fill=color_for(line))
            y += line_h
        # cursor
        if int(now * 2) % 2 == 0:
            cx = 20 + len(shown[-1]) * char_w if shown else 20
            d.rectangle([cx, y - line_h + 3, cx + char_w - 2, y - 3], fill=DIM)

        if lapse and not (banner and now <= banner_until):
            bw = d.textlength(lapse, font=small) + 30
            d.rounded_rectangle([W - bw - 20, term_top - 4, W - 20, term_top + 26], radius=8, fill=(30, 60, 90))
            d.text((W - bw - 5, term_top + 2), lapse, font=small, fill=(190, 225, 255))
        if banner and now <= banner_until:
            bw = d.textlength(banner, font=small) + 30
            d.rounded_rectangle([W - bw - 20, term_top - 4, W - 20, term_top + 26], radius=8, fill=(70, 60, 20))
            d.text((W - bw - 5, term_top + 2), banner, font=small, fill=(255, 230, 150))

        cap_h = 104
        d.rectangle([0, H - cap_h, W, H], fill=CAPTION_BG)
        if caption:
            words, rows_txt, cur = caption.split(), [], ""
            for w in words:
                trial = (cur + " " + w).strip()
                if d.textlength(trial, font=sans) > W - 60:
                    rows_txt.append(cur)
                    cur = w
                else:
                    cur = trial
            rows_txt.append(cur)
            if len(rows_txt) > 3:
                raise SystemExit(f"caption too long for 3 lines: {caption!r}")
            ty = H - cap_h + (cap_h - 30 * len(rows_txt)) // 2
            for r in rows_txt:
                d.text((30, ty), r, font=sans, fill=(255, 255, 255))
                ty += 30
        ff.stdin.write(img.tobytes())
    ff.stdin.close()
    ff.wait()
    print(f"rendered {frames} frames ({total:.1f}s) -> {args.mp4}")
    return ff.returncode


if __name__ == "__main__":
    raise SystemExit(main())
