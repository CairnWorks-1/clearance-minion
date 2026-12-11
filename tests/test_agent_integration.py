"""End-to-end through the real OpenMinion 0.1.26 runtime, with a scripted model.

The fake server (tests/fake_llm.py) stands in for the model so these tests run
in CI without a GPU or network. Everything else is real: OpenMinion's setup
command, the Agent/subagent runtime, the action policy that pauses
``write_disclosure`` for approval, and Clearance's verification of answers.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from fake_llm import FakeLLM, chat_reply, submit_output_args

from test_inventory import build_project

GOOD = {"items": [{"package": "vaguebsd", "spdx": "BSD-3-Clause", "quote": "Neither the name of the project", "confidence": 0.9}]}
WRONG = {"items": [{"package": "vaguebsd", "spdx": "MIT", "quote": "Neither the name of the project", "confidence": "high"}]}
ADVICE = {"items": [{"package": "slugger", "action": "dev-only", "reason": "It is only used in tests."}]}


def responder(first_answer: dict, log: list, repeat_write: bool = False, writer_calls_tool: bool = True, seen_temps=None, source=None):
    state = {"identify_calls": 0, "wrote": False}

    def respond(payload: dict) -> dict:
        log.append(payload)
        internal = submit_output_args(payload)
        if internal is not None:
            if set(internal) == {"final_answer"}:
                internal["final_answer"] = "Disclosure written."
            return chat_reply("", [{"name": "submit_output", "arguments": internal}])
        last_user = next((m["content"] for m in reversed(payload["messages"]) if m["role"] == "user"), "")
        tools = {t["function"]["name"] for t in payload.get("tools", [])}
        if "write_disclosure" in tools and not writer_calls_tool:
            return chat_reply("I could not safely update the task conditions.")
        if "write_disclosure" in tools:
            done = sum(m.get("role") == "tool" for m in payload["messages"])
            if not done or (repeat_write and done == 1):
                return chat_reply("", [{"name": "write_disclosure", "arguments": {"filename": "DEPENDENCIES.md"}}])
            return chat_reply("Wrote DEPENDENCIES.md for review.")
        if "could not accept" in last_user:
            if seen_temps is not None:
                seen_temps.append(source.temperature)
            return chat_reply(json.dumps(GOOD))
        if "Identify these licenses" in last_user:
            state["identify_calls"] += 1
            return chat_reply("```json\n" + json.dumps(first_answer) + "\n```")
        if "Flagged dependencies" in last_user:
            return chat_reply(json.dumps(ADVICE))
        return chat_reply("ok")

    return respond


@pytest.fixture()
def isolated_env(monkeypatch):
    for key in ("OPENMINION_HOME", "OPENMINION_DATA_ROOT"):
        monkeypatch.delenv(key, raising=False)
    yield
    # runtime.activate() sets these for the process; do not leak into other tests
    for key in ("OPENMINION_HOME", "OPENMINION_DATA_ROOT"):
        os.environ.pop(key, None)


class StubSource:
    """Stands in for the shim: a mutable sampling temperature and no call log."""

    def __init__(self):
        self.temperature = 0.2
        self.calls = []

    def calls_between(self, start, end):
        return []


def run_pipeline(tmp_path: Path, first_answer: dict, approve: bool, repeat_write: bool = False,
                 writer_calls_tool: bool = True, seen_temps=None, source=None):
    from clearance import pipeline
    from clearance.agent import ClearanceAgent
    from clearance.runtime import ModelSettings, activate, ensure_config

    project = tmp_path / "app"
    if not project.exists():
        build_project(tmp_path)
    log: list = []
    asked: list = []
    with FakeLLM(responder(first_answer, log, repeat_write, writer_calls_tool, seen_temps, source)) as fake:
        state = tmp_path / "state"
        cfg = ensure_config(state, ModelSettings(base_url=fake.base_url, model="fake-model", request_timeout=30, turn_timeout=120))
        activate(state)

        def approval(tool, args, approval_id):
            asked.append((tool, args))
            return approve

        out = pipeline.run(
            project,
            state_dir=state,
            agent_factory=lambda: ClearanceAgent(cfg, "test-session", turn_timeout=120),
            approval=approval,
            model_label="fake",
            say=lambda m: None,
            receipts_dir=tmp_path / "receipts",
            call_source=source,
        )
    return project, out, asked, log


def test_full_run_with_retry_and_approved_write(tmp_path, isolated_env):
    project, out, asked, log = run_pipeline(tmp_path, WRONG, approve=True)
    rows = {r.package: r for r in out.result.rows}
    # first answer (MIT) failed the fingerprint; the retry on the same thread fixed it
    assert rows["vaguebsd"].spdx == "BSD-3-Clause" and rows["vaguebsd"].basis == "agent-verified"
    kinds = [t["kind"] for t in out.receipts]
    assert kinds == ["identify", "identify-retry", "advise", "finalize"]
    # the advisor said dev-only for a runtime dependency: vetoed
    assert rows["slugger"].advice == "legal-review" and "dev-only rejected" in rows["slugger"].advice_reason
    # OpenMinion paused the write for approval, exactly once
    assert [a[0] for a in asked] == ["write_disclosure"]
    assert out.written and (project / "DEPENDENCIES.md").is_file()
    receipt = json.loads(next((tmp_path / "receipts").glob("*.json")).read_text())
    assert receipt["written"] is True and receipt["turns"][0]["run_id"]


def test_denied_write_leaves_project_untouched(tmp_path, isolated_env):
    project, out, asked, _ = run_pipeline(tmp_path, GOOD, approve=False)
    assert [a[0] for a in asked] == ["write_disclosure"]
    assert not out.written and not (project / "DEPENDENCIES.md").exists()
    assert [t["kind"] for t in out.receipts] == ["identify", "advise", "finalize"]


def test_cache_skips_the_model_on_rerun(tmp_path, isolated_env):
    run_pipeline(tmp_path, GOOD, approve=True)
    _, out, _, log = run_pipeline(tmp_path, GOOD, approve=True)
    rows = {r.package: r for r in out.result.rows}
    assert rows["vaguebsd"].basis == "cache"
    assert "identify" not in [t["kind"] for t in out.receipts]


def test_repeated_identical_write_in_one_loop_is_deduplicated_by_openminion(tmp_path, isolated_env):
    project, out, asked, log = run_pipeline(tmp_path, GOOD, approve=True, repeat_write=True)
    writes = [p for p in log if any(t["function"]["name"] == "write_disclosure" for t in p.get("tools", []))]
    assert len(writes) >= 2  # the model asked twice
    assert [a[0] for a in asked] == ["write_disclosure"]  # the operator was asked once
    assert out.written and (project / "DEPENDENCIES.md").is_file()


def test_write_once_gate_denies_repeats_without_asking(tmp_path):
    from clearance import agent

    asked, dupes, notes = [], [], []
    gate = agent.write_once(lambda *a: asked.append(a) or True, dupes, notes.append)
    agent._PENDING_WRITE.clear()
    agent._PENDING_WRITE.update(written=False)
    assert gate("write_disclosure", {"filename": "DEPENDENCIES.md"}, "id-1") is True
    agent._PENDING_WRITE["written"] = True
    assert gate("write_disclosure", {"filename": "DEPENDENCIES.md"}, "id-2") is False
    assert len(asked) == 1 and dupes == ["id-2"] and "denied without asking" in notes[0]


def test_needs_a_human_is_cached_too(tmp_path, isolated_env):
    other = {"items": [{"package": "vaguebsd", "spdx": "OTHER", "quote": "Neither the name of the project", "confidence": "low"}]}
    _, first, _, _ = run_pipeline(tmp_path, other, approve=False)
    assert [t["kind"] for t in first.receipts][0] == "identify"
    assert "needs a human" in {r.package: r for r in first.result.rows}["vaguebsd"].note
    _, second, _, _ = run_pipeline(tmp_path, other, approve=False)
    assert "identify" not in [t["kind"] for t in second.receipts]
    assert "(cached)" in {r.package: r for r in second.result.rows}["vaguebsd"].note


def test_writer_that_skips_the_tool_falls_back_to_asking_directly(tmp_path, isolated_env):
    project, out, asked, _ = run_pipeline(tmp_path, GOOD, approve=True, writer_calls_tool=False)
    assert [a[0] for a in asked] == ["write_disclosure"]
    assert out.written and (project / "DEPENDENCIES.md").is_file()
    finalize = next(t for t in out.receipts if t["kind"] == "finalize")
    assert finalize["approval_requested"] is False and "fallback" in finalize["outcome"]


def test_retry_is_sampled_at_a_higher_temperature(tmp_path, isolated_env):
    source, temps = StubSource(), []
    _, out, _, _ = run_pipeline(tmp_path, WRONG, approve=False, seen_temps=temps, source=source)
    assert temps == [0.8] and source.temperature == 0.2  # raised for the retry only, then restored
    retry = next(t for t in out.receipts if t["kind"] == "identify-retry")
    assert retry["temperature"] == 0.8
