"""Command line entry point: ``clearance check``, ``clearance doctor`` and ``clearance replay``."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__
from .pipeline import DISCLOSURE, run
from .runtime import ModelSettings, activate, ensure_config

DEFAULT_BASE_URL = os.environ.get("CLEARANCE_BASE_URL", "http://127.0.0.1:8085/v1")
DEFAULT_MODEL = os.environ.get("CLEARANCE_MODEL", "qwen3.5-2b")
DEFAULT_PROVIDER = os.environ.get("CLEARANCE_PROVIDER", "custom-openai-compatible")

_T0 = time.time()


def say(msg: str) -> None:
    print(f"[{time.time() - _T0:6.1f}s] {msg}", flush=True)


def _settings(args: argparse.Namespace) -> ModelSettings:
    base = args.base_url if args.provider.startswith("custom") else (args.base_url if args.base_url_set else None)
    return ModelSettings(
        provider=args.provider,
        base_url=base,
        model=args.model,
        request_timeout=args.request_timeout,
        turn_timeout=args.turn_timeout,
    )


def _endpoint_ok(base_url: str | None) -> tuple[bool, str]:
    if not base_url:
        return True, "preset endpoint (not probed)"
    url = base_url.rstrip("/") + "/models"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.load(resp)
        ids = [m.get("id") for m in data.get("data", [])]
        return True, f"reachable; models: {', '.join(map(str, ids)) or 'none listed'}"
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return False, f"not reachable ({exc})"


def make_approval(mode: str, preview: dict[str, str]):
    """Build the approval callback handed to OpenMinion for confirmations."""

    def decide(tool_name: str, tool_args: dict[str, Any], approval_id: str) -> bool:
        print()
        # "local" (--no-agent) and "direct" (the writer never called its tool,
        # F2) are Clearance's own prompts, not an OpenMinion approval.
        if approval_id in {"local", "direct"}:
            print("  +-- Clearance asks before writing (no OpenMinion approval) " + "-" * 4)
        else:
            print("  +-- OpenMinion asks for approval " + "-" * 30)
        print(f"  | tool: {tool_name}({json.dumps(tool_args)})")
        print(f"  | approval id: {approval_id}")
        if tool_name == "write_disclosure":
            text = preview.get("content", "")
            head = text.splitlines()[:8]
            print(f"  | will write {DISCLOSURE} ({len(text.splitlines())} lines):")
            for line in head:
                print(f"  |   {line[:96]}")
        print("  +" + "-" * 62)
        if mode == "yes":
            print("  approved (--yes)")
            return tool_name == "write_disclosure"
        if mode == "no":
            print("  denied (--no-write)")
            return False
        try:
            answer = input("  Allow once? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        return tool_name == "write_disclosure" and answer in {"y", "yes"}

    return decide


def cmd_check(args: argparse.Namespace) -> int:
    project = Path(args.project).resolve()
    state_dir = (project / ".clearance") if not args.state_dir else Path(args.state_dir).resolve()
    receipts_dir = Path(args.receipts).resolve() if args.receipts else state_dir / "receipts"
    settings = _settings(args)
    say(f"clearance {__version__}: checking {project.name}/")

    factory = None
    shim = None
    if not args.no_agent:
        ok, info = _endpoint_ok(settings.base_url)
        say(f"model: {settings.label} - {info}")
        if not ok:
            say("start a local model first (scripts/local-model.sh) or pass --no-agent")
            return 2
        runtime_settings = settings
        if settings.base_url and not args.no_shim:
            from dataclasses import replace

            from .shim import Shim

            state_dir.mkdir(parents=True, exist_ok=True)
            shim = Shim(settings.base_url, log_path=str(state_dir / "model-calls.jsonl"), temperature=settings.temperature).start()
            runtime_settings = replace(settings, base_url=shim.base_url)
            say(f"compat shim on: merges system messages, maps named tool_choice to required, sends temperature {settings.temperature}")
        config_path = ensure_config(state_dir, runtime_settings)
        activate(state_dir)
        from .agent import ClearanceAgent

        session_id = f"clearance-{project.name}"

        def factory():
            return ClearanceAgent(config_path, session_id, turn_timeout=settings.turn_timeout, progress=lambda m: say(f"agent: {m}"))
    else:
        say("model: none (--no-agent); unresolved licenses go to review")

    preview: dict[str, str] = {}
    approval = make_approval("yes" if args.yes else "no" if args.no_write else "ask", preview)

    # The preview needs the rendered Markdown, which exists only once the run
    # reaches the write step; read it lazily.
    from . import pipeline

    def approval_with_preview(tool_name: str, tool_args: dict[str, Any], approval_id: str) -> bool:
        preview["content"] = pipeline.PREVIEW.get("content", "")
        return approval(tool_name, tool_args, approval_id)

    outcome = run(
        project,
        state_dir=state_dir,
        agent_factory=factory,
        approval=approval_with_preview,
        env=Path(args.env).resolve() if args.env else None,
        online=args.online,
        model_label=None if args.no_agent else f"{settings.provider}:{settings.model}",
        say=say,
        receipts_dir=receipts_dir,
        call_source=shim,
    )
    if shim is not None:
        shim.stop()
    if outcome.written:
        say(f"wrote {DISCLOSURE} ({len(outcome.markdown.splitlines())} lines)")
    else:
        say(f"{DISCLOSURE} not written")
    if outcome.summary:
        say(f"agent summary: {outcome.summary}")
    if outcome.receipts:
        parts = []
        for t in outcome.receipts:
            calls = len(t["model_calls"]) if "model_calls" in t else t.get("llm_calls")
            parts.append(f"{t['kind']} {t['seconds']:.0f}s/{calls if calls is not None else '?'} calls")
        total = sum(len(t.get("model_calls", [])) for t in outcome.receipts)
        say(f"agent turns: {len(outcome.receipts)}, model calls: {total or '?'} ({'; '.join(parts)})")
    if outcome.receipt_path:
        try:
            shown = outcome.receipt_path.relative_to(Path.cwd())
        except ValueError:
            shown = outcome.receipt_path.name
        say(f"receipt: {shown}")
    if args.json:
        print(json.dumps({"overall": outcome.result.overall, "counts": outcome.result.counts}, indent=2))
    return {"blocked": 1, "needs review": 1}.get(outcome.result.overall, 0) if args.strict else 0


def cmd_doctor(args: argparse.Namespace) -> int:
    import openminion

    settings = _settings(args)
    print(f"clearance {__version__}, openminion {openminion.OPENMINION_VERSION}, python {sys.version.split()[0]}")
    ok, info = _endpoint_ok(settings.base_url)
    print(f"endpoint  {settings.label}: {info}")
    state_dir = Path(args.state_dir or ".clearance").resolve()
    try:
        cfg = ensure_config(state_dir, settings)
        print(f"config    private OpenMinion config written ({cfg.relative_to(state_dir.parent)})")
    except RuntimeError as exc:
        print(f"config    FAILED: {exc}")
        return 1
    return 0 if ok else 2


def cmd_replay(args: argparse.Namespace) -> int:
    """Print a recorded run from its receipt. No model is called and nothing is written."""
    path = Path(args.receipt)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read receipt {path.name}: {exc}")
        return 2
    print(f"replaying recorded receipt {path.name} (no model is called; nothing is written)")
    model = data.get("model") or "none (metadata only)"
    total = data.get("model_calls_total")
    print(f"project {data.get('project')}, model {model}, {data.get('seconds', '?')} s"
          + (f", {total} model calls" if total is not None else ""))
    for i, t in enumerate(data.get("turns") or [], 1):
        calls = t.get("model_calls") or []
        print(f"\nturn {i}: {t.get('kind')} ({t.get('agent', '?')}) {t.get('seconds', 0):.1f}s, "
              f"{len(calls) or t.get('llm_calls', '?')} model calls, brain_status={t.get('brain_status')}"
              + (f", error_code={t['error_code']}" if t.get("error_code") else ""))
        print(f"  subject: {t.get('subject')}")
        print(f"  outcome: {t.get('outcome')}")
        if t.get("detail"):
            print(f"  detail:  {str(t['detail'])[:args.width]}")
        if t.get("approval_requested") is not None:
            print(f"  approval requested: {t['approval_requested']}")
        for c in calls:
            fixes = ", ".join(c.get("fixes") or []) or "-"
            print(f"    call {c.get('n')}: {c.get('purpose')} {c.get('seconds', 0):.1f}s "
                  f"{c.get('prompt_tokens')}->{c.get('completion_tokens')} tokens, shim fixes: {fixes}")
    counts = data.get("counts") or {}
    print(f"\nverdict: {data.get('overall')} ({', '.join(f'{v} {n}' for v, n in sorted(counts.items()))})")
    for r in data.get("rows") or []:
        if r.get("verdict") in {"review", "blocked"}:
            advice = f"; advice: {r['advice']}" if r.get("advice") else ""
            print(f"  {r.get('verdict'):8} {r.get('package')} {r.get('version')} ({r.get('scope')}, "
                  f"{r.get('spdx') or 'unknown'}): {str(r.get('reason'))[:args.width]}{advice}")
    print(f"DEPENDENCIES.md written in that run: {data.get('written')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clearance", description="Dependency license clearance agent (OpenMinion).")
    parser.add_argument("--version", action="version", version=f"clearance {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def model_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--provider", default=DEFAULT_PROVIDER, help="OpenMinion setup preset (default: custom-openai-compatible)")
        p.add_argument("--base-url", default=None, help=f"OpenAI-compatible endpoint (default: {DEFAULT_BASE_URL})")
        p.add_argument("--model", default=DEFAULT_MODEL, help=f"model id (default: {DEFAULT_MODEL})")
        p.add_argument("--request-timeout", type=int, default=300)
        p.add_argument("--turn-timeout", type=int, default=900)
        p.add_argument("--state-dir", default=None, help="where Clearance keeps its OpenMinion home and cache")

    check = sub.add_parser("check", help="check a project and write DEPENDENCIES.md after approval")
    check.add_argument("project", nargs="?", default=".")
    check.add_argument("--env", help="virtualenv to read installed metadata from (default: <project>/.venv)")
    check.add_argument("--online", action="store_true", help="look up packages that are not installed on PyPI")
    check.add_argument("--no-agent", action="store_true", help="metadata only; no model calls")
    check.add_argument("--no-shim", action="store_true", help="talk to the endpoint directly (reproduces the llama.cpp findings)")
    group = check.add_mutually_exclusive_group()
    group.add_argument("--yes", action="store_true", help="approve the file write without asking")
    group.add_argument("--no-write", action="store_true", help="deny the file write")
    check.add_argument("--receipts", help="directory for run receipts (default: <state-dir>/receipts)")
    check.add_argument("--json", action="store_true", help="print the verdict counts as JSON")
    check.add_argument("--strict", action="store_true", help="exit 1 when the verdict is blocked or needs review")
    model_opts(check)
    check.set_defaults(func=cmd_check)

    doctor = sub.add_parser("doctor", help="check the model endpoint and write the private OpenMinion config")
    model_opts(doctor)
    doctor.set_defaults(func=cmd_doctor)

    replay = sub.add_parser("replay", help="print a recorded run from its receipt JSON (no model needed)")
    replay.add_argument("receipt", help="receipt JSON, for example receipts/demo/linkcard-agent-approved.json")
    replay.add_argument("--width", type=int, default=160, help="truncate long fields to this many characters")
    replay.set_defaults(func=cmd_replay)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.base_url_set = getattr(args, "base_url", None) is not None
    if getattr(args, "base_url", None) is None:
        args.base_url = DEFAULT_BASE_URL
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
