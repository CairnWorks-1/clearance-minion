"""Reproduce the OpenMinion building-block findings offline, in about a minute.

    .venv/bin/python scripts/repro_findings.py            # print the table
    .venv/bin/python scripts/repro_findings.py --json out.json
    .venv/bin/python scripts/repro_findings.py --only F4      # one finding (F3b, F6, ... also work)

It sets up a throwaway OpenMinion home (the real ``openminion setup`` command,
``custom-openai-compatible`` preset) pointed at the scripted server in
``tests/fake_llm.py``, then drives the real ``Agent`` runtime and records
every request OpenMinion sends. The scripted server stands in for the model so
the behaviour is deterministic. The same behaviour was first seen against a
real local model (Qwen3.5-2B on llama.cpp); see receipts/ and
BUILDING_BLOCKS_TESTED.md.

Each check prints what was expected and what happened. No absolute paths are
printed.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "src"))

from fake_llm import FakeLLM, chat_reply, scripted  # noqa: E402

from clearance.shim import purpose_of  # noqa: E402

ANSWER = '{"spdx": "MIT", "quote": "Permission is hereby granted, free of charge"}'
MODE = {"name": "default"}
REQUESTS: list[dict] = []
_tool_then_answer = scripted([{"name": "read_license", "arguments": {"package": "foo"}}], ANSWER)


def schema_title(payload: dict) -> str | None:
    for tool in payload.get("tools", []):
        if tool.get("function", {}).get("name") == "submit_output":
            return tool["function"].get("parameters", {}).get("title")
    return None


def responder(payload: dict) -> dict:
    REQUESTS.append(payload)
    title = schema_title(payload)
    if MODE["name"] == "model-ignores-tool" and title is None:
        return chat_reply(ANSWER)  # a model that answers without calling the forced tool
    if MODE["name"] == "judge-invents-memory-ref" and title == "ClosureJudgment":
        args = {
            "satisfied": True,
            "next_action": "close",
            "final_answer": ANSWER,
            "memory_use_refs": [{"record_id": "mem-1", "use_kind": "used", "producer_kind": "model", "producer_id": "x"}],
        }
        return chat_reply("", [{"name": "submit_output", "arguments": args}])
    if MODE["name"] == "model-repeats-tool" and title is None:
        offered = {t["function"]["name"] for t in payload.get("tools", [])}
        done = sum(1 for m in payload.get("messages", []) if m.get("role") == "tool")
        if "read_license" in offered and done < 2:
            return chat_reply("", [{"name": "read_license", "arguments": {"package": "foo"}}])
    return _tool_then_answer(payload)


def run(agent_kwargs: dict, message: str, mode: str = "default"):
    """Run one Agent turn; return (result or None, exception or None, requests sent)."""
    from openminion import Agent

    MODE["name"] = mode
    start = len(REQUESTS)
    result = error = None
    with Agent(**agent_kwargs) as agent:
        try:
            result = agent.run(message, timeout_seconds=120)
        except Exception as exc:  # noqa: BLE001 - we report whatever the SDK raises
            error = exc
    return result, error, REQUESTS[start:]


def purposes(requests: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for p in requests:
        key = purpose_of(p)
        out[key] = out.get(key, 0) + 1
    return out


def system_text(payload: dict) -> str:
    return "\n".join(
        m["content"] if isinstance(m.get("content"), str) else json.dumps(m.get("content"))
        for m in payload.get("messages", [])
        if m.get("role") == "system"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", type=Path)
    ap.add_argument("--only", default="", help="comma-separated finding ids to run, for example F4 or F9,F10")
    args = ap.parse_args()
    only = {x.strip().upper() for x in args.only.split(",") if x.strip()}

    def want(*ids: str) -> bool:
        return not only or bool(only & set(ids))

    json_out = args.json.resolve() if args.json else None  # before the chdir below
    caller_cwd = Path.cwd()
    home = Path(tempfile.mkdtemp(prefix="clearance-repro-"))
    os.chdir(home)  # keep the caller's paths out of the prompts we inspect
    findings: list[dict] = []

    def report(fid: str, title: str, expected: str, observed: str, reproduced: bool, evidence: dict) -> None:
        if not want(*fid.split("/")):
            return
        findings.append(dict(id=fid, title=title, expected=expected, observed=observed, reproduced=reproduced, evidence=evidence))
        mark = "REPRODUCED" if reproduced else "not reproduced"
        print(f"\n[{fid}] {title}: {mark}\n  expected: {expected}\n  observed: {observed}")
        for k, v in evidence.items():
            print(f"  {k}: {v}")

    with FakeLLM(responder) as fake:
        env = dict(
            os.environ,
            OPENMINION_HOME=str(home),
            OPENMINION_DATA_ROOT=str(home / ".openminion"),
            OPENAI_COMPATIBLE_API_KEY="local-no-key",
        )
        subprocess.run(
            [sys.executable, "-m", "openminion", "setup", "--no-chat", "--provider", "custom-openai-compatible",
             "--base-url", fake.base_url, "--model", "fake-model"],
            env=env, check=True, capture_output=True,
        )
        os.environ.update(env)
        cfg_path = home / ".openminion" / "agents.json"
        cfg = json.loads(cfg_path.read_text())

        import openminion
        from openminion import Agent, subagent, tool
        from pydantic import BaseModel

        print(f"openminion {getattr(openminion, '__version__', '?')}, preset custom-openai-compatible, scripted model")

        class LicenseAnswer(BaseModel):
            spdx: str
            quote: str

        @tool(min_scope="READ_ONLY", idempotent=True)
        def read_license(package: str) -> str:
            """Return the license text shipped with an installed package."""
            return "MIT License. Permission is hereby granted, free of charge, to any person"

        base = dict(config_path=str(cfg_path), instructions="Call read_license, then reply with JSON {spdx, quote}.")

        # F1: call amplification ------------------------------------------------
        if want('F1'):
            r, e, reqs = run(dict(base, tools=[read_license], output_type=LicenseAnswer, session_id="f1"),
                             "Identify the license of package foo.")
            r0, e0, reqs0 = run(dict(base, instructions="Reply with JSON {spdx, quote}.", output_type=LicenseAnswer, session_id="f1b"),
                                "The text says: Permission is hereby granted, free of charge. Which license?")
            report(
                "F1", "One Agent.run makes many model calls",
                "about 2 calls for one tool call plus one answer",
                f"{len(reqs)} model calls for one tool + output_type turn; {len(reqs0)} for a no-tool turn",
                len(reqs) >= 6,
                {"by purpose (tool turn)": purposes(reqs),
                 "llm_call_counts_by_purpose": (r.metadata.get("llm_call_counts_by_purpose") if r else repr(e)),
                 "prompt characters sent (tool turn)": sum(len(json.dumps(p.get("messages", []))) for p in reqs),
                 "by purpose (no-tool turn)": purposes(reqs0)},
            )

        # F2: forced_tools is not enforced ----------------------------------------
        if want('F2'):
            r, e, reqs = run(dict(base, tools=[read_license], forced_tools=["read_license"], session_id="f2"),
                             "Identify the license of package foo.", mode="model-ignores-tool")
            app_choices = [p.get("tool_choice", "<absent>") for p in reqs if schema_title(p) is None]
            tool_calls = (r.stats or {}).get("tool_calls") if r else None
            report(
                "F2", "forced_tools does not force the tool",
                "first request sends tool_choice naming read_license (or the run fails if the tool is never called)",
                f"tool_choice on application requests: {app_choices}; run finished with tool_calls={tool_calls}"
                + (f", raised {type(e).__name__}" if e else f", run_state={r.run_state}"),
                all(c in ("auto", "<absent>", None) for c in app_choices) and not e,
                {"text": (r.text[:80] if r else repr(e)[:120])},
            )

        # F3 + F4: invalid memory_use_refs from the judge -> error returned as success
        if want('F3', 'F4', 'F3b'):
            r, e, reqs = run(dict(base, tools=[read_license], session_id="f3"),
                             "Identify the license of package foo.", mode="judge-invents-memory-ref")
            md = r.metadata if r else {}
            report(
                "F3/F4", "Closure judge rejects an invented memory ref; Agent.run still returns success",
                "the bad reference is dropped, or Agent.run raises",
                (f"raised {type(e).__name__}: {str(e)[:100]}" if e else
                 f"no exception, run_state={r.run_state!r}, text={r.text[:70]!r}"),
                bool(r) and md.get("brain_status") == "error",
                {"metadata.brain_status": md.get("brain_status"), "metadata.error_code": md.get("error_code"),
                 "metadata.error_details": str(md.get("error_details"))[:160],
                 "judge schema offers memory_use_refs": any(
                     "memory_use_refs" in json.dumps(p.get("tools", [])) for p in reqs if schema_title(p) == "ClosureJudgment")},
            )
            r2, e2, _ = run(dict(base, tools=[read_license], output_type=LicenseAnswer, session_id="f3b"),
                            "Identify the license of package foo.", mode="judge-invents-memory-ref")
            report(
                "F3b", "Same failure with output_type",
                "the valid JSON answer is returned, or a runtime error names the closure failure",
                f"raised {type(e2).__name__}" if e2 else f"returned output={getattr(r2, 'output', None)!r}",
                e2 is not None and type(e2).__name__ == "AgentOutputValidationError",
                {"message": (str(e2)[:160] if e2 else "")},
            )

        # F5, F7, F12, F13: what every request carries ----------------------------
        if want('F5', 'F7', 'F8', 'F12', 'F13'):
            r, e, reqs = run(dict(base, tools=[read_license], session_id="f5"), "Identify the license of package foo.")
            tool_turn = next((p for p in reqs if schema_title(p) is None and p.get("tools")), reqs[0])
            sys_txt = system_text(tool_turn)
            report(
                "F5", "Built-in prompt forbids license information",
                "no hard-coded content rule that contradicts the agent's instructions",
                "system prompt contains: "
                + ("'Never expose raw JSON, provider metadata, source URLs, or license information'"
                   if "license information" in sys_txt else "(not found)"),
                "license information" in sys_txt,
                {"requests carrying it": sum("license information" in system_text(p) for p in reqs), "of": len(reqs)},
            )
            max_sys = max(sum(1 for m in p.get("messages", []) if m.get("role") == "system") for p in REQUESTS)
            report(
                "F7", "Several system messages per request",
                "one leading system message (strict chat templates such as Qwen3.5's require it)",
                f"up to {max_sys} system messages in one request",
                max_sys > 1, {},
            )
            enabled = ""
            for line in sys_txt.splitlines():
                if line.strip().startswith("- enabled_tools:"):
                    enabled = line.split(":", 1)[1]
            names = [n.strip() for n in enabled.split(",") if n.strip()]
            report(
                "F12", "Tool turns describe the whole runtime, not the agent",
                "only the tools passed to Agent(tools=[read_license]); no host paths",
                f"'enabled_tools' lists {len(names)} tools; cwd and workspace_root are absolute host paths",
                len(names) > 1 and str(Path.cwd()) in sys_txt,
                {"sample": ", ".join(names[:8]) + (", ..." if len(names) > 8 else ""),
                 "includes exec.run": "exec.run" in names, "includes git.commit": "git.commit" in names,
                 "host cwd present in prompt": str(Path.cwd()) in sys_txt},
            )
            props = next((t["function"]["parameters"].get("properties", {}) for t in tool_turn.get("tools", [])
                          if t["function"]["name"] == "read_license"), {})
            report(
                "F13", "Runtime adds task_update to user tool schemas",
                "read_license schema has only 'package'",
                f"read_license properties sent to the model: {sorted(props)}",
                "task_update" in props, {},
            )
            named = [p for p in reqs if isinstance(p.get("tool_choice"), dict)]
            report(
                "F8", "Internal structured calls use a named tool_choice (OpenMinion half only)",
                "for llama.cpp: tool_choice 'required' with the single tool (llama.cpp ignores the named form; "
                "that half needs a real server, see BUILDING_BLOCKS_TESTED.md)",
                f"{len(named)} of {len(reqs)} requests send a named tool_choice",
                bool(named),
                {"schemas": sorted({schema_title(p) or "?" for p in named}),
                 "example": json.dumps(named[0]["tool_choice"]) if named else ""},
            )

        # F16: repeated identical tool call -> final answer from a context-free prompt
        if want('F16'):
            r, e, reqs = run(dict(base, instructions="You are LICENSE-READER-7. Call read_license, then reply with JSON {spdx, quote}.",
                                  tools=[read_license], session_id="f16"),
                             "Identify the license of package foo.", mode="model-repeats-tool")
            forced = [p for p in reqs if "repeated an identical successful tool batch" in system_text(p)]
            has_instr = any("LICENSE-READER-7" in json.dumps(p.get("messages", [])) for p in forced)
            report(
                "F16", "Repeat guard writes the final answer without the agent's instructions",
                "the forced final-answer call keeps the agent's instructions and output format",
                (f"{len(forced)} forced final-answer call(s); agent instructions present: {has_instr}; "
                 f"prompt size {len(json.dumps(forced[0].get('messages', []))) if forced else 0} chars"),
                bool(forced) and not has_instr,
                {"forced prompt starts": (system_text(forced[0])[:90] + "...") if forced else ""},
            )

        # F6, F11: result fields --------------------------------------------------
        if want('F6', 'F11'):
            r, e, _ = run(dict(base, instructions="Reply with one short sentence.", name="license-reader", session_id="f6"),
                          "Say hello.")
            report(
                "F6", "result.text carries the default agent's name",
                "text without a prefix, or prefixed with Agent(name='license-reader')",
                f"text={r.text[:60]!r}" if r else repr(e),
                bool(r) and r.text.startswith("openminion:"), {},
            )
            report(
                "F11", "metadata['model'] is not the model",
                "fake-model",
                f"metadata['model']={r.metadata.get('model')!r}" if r else repr(e),
                bool(r) and r.metadata.get("model") != "fake-model", {},
            )

        # F15: configured temperature is not sent ------------------------------
        if want('F15'):
            if not REQUESTS:  # --only F15: make at least one request to inspect
                run(dict(base, instructions="Reply with one short sentence.", session_id="f15"), "Say hello.")
            sent = sorted({json.dumps(p.get("temperature")) for p in REQUESTS})
            temps = {k: v.get("temperature") for k, v in cfg.get("providers", {}).items() if isinstance(v, dict)}
            report(
                "F15", "Configured temperature is not sent",
                f"requests carry temperature {temps.get('openai')} (providers.openai.temperature)",
                f"temperature values seen across {len(REQUESTS)} requests: {sent}",
                sent == ["null"], {},
            )

        # F9, F10: configuration and API surface ---------------------------------
        if want('F9', 'F10'):
            caps = {k: v.get("max_tokens") for k, v in cfg.get("providers", {}).items() if isinstance(v, dict)}
            report(
                "F9", "Preset ships max_tokens 0 (no cap)",
                "a finite default output cap",
                f"providers max_tokens after setup: {caps}",
                0 in caps.values(), {},
            )
            a_params, s_params = set(inspect.signature(Agent).parameters), set(inspect.signature(subagent).parameters)
            missing = sorted(p for p in ("forced_tools", "session_id", "approval_callback", "config_path") if p in a_params and p not in s_params)
            report(
                "F10", "subagent() does not mirror Agent()",
                "the docstring says parameters mirror Agent",
                f"Agent parameters missing from subagent(): {missing}",
                bool(missing), {},
            )

    if only and not findings:
        print(f"no finding matches --only {args.only}; ids are F1-F13, F3b, F15, F16 (F14 needs a real model)")
        return 2
    n = sum(f["reproduced"] for f in findings)
    print(f"\n{n}/{len(findings)} findings reproduced; {len(REQUESTS)} model requests in total.")
    if json_out:
        json_out.write_text(json.dumps(findings, indent=2, default=str))
    os.chdir(caller_cwd)
    shutil.rmtree(home, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
