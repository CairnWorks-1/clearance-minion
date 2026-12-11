import json
import urllib.request

from clearance.agent import AdviceList, LicenseCalls, parse_json, reply_text
from clearance.shim import Shim, fix_payload, purpose_of
from fake_llm import FakeLLM, chat_reply


def test_merges_leading_system_messages_and_moves_late_ones():
    payload = {
        "messages": [
            {"role": "system", "content": "A"},
            {"role": "system", "content": "B"},
            {"role": "user", "content": "hi"},
            {"role": "system", "content": "C"},
        ]
    }
    fixes = fix_payload(payload)
    assert payload["messages"][0] == {"role": "system", "content": "A\n\nB"}
    assert payload["messages"][2] == {"role": "user", "content": "[system note]\nC"}
    assert "merged-2-system" in fixes and "late-system-to-user" in fixes


def test_named_tool_choice_becomes_required_with_only_that_tool():
    payload = {
        "messages": [{"role": "user", "content": "x"}],
        "tools": [
            {"type": "function", "function": {"name": "submit_output", "parameters": {"title": "FreshnessContract"}}},
            {"type": "function", "function": {"name": "other"}},
        ],
        "tool_choice": {"type": "function", "function": {"name": "submit_output"}},
    }
    fixes = fix_payload(payload)
    assert payload["tool_choice"] == "required"
    assert [t["function"]["name"] for t in payload["tools"]] == ["submit_output"]
    assert "named-tool-choice-to-required" in fixes
    assert purpose_of(payload) == "FreshnessContract"


def test_closure_schema_loses_memory_refs():
    params = {"title": "ClosureJudgment", "properties": {"satisfied": {}, "memory_use_refs": {}}, "required": ["satisfied"]}
    payload = {"messages": [], "tools": [{"type": "function", "function": {"name": "submit_output", "parameters": params}}]}
    assert "closure-schema-drop-memory-refs" in fix_payload(payload)
    assert "memory_use_refs" not in params["properties"]


def test_temperature_added_only_when_missing():
    payload = {"messages": [{"role": "user", "content": "x"}]}
    assert fix_payload(payload, temperature=0.2) == ["temperature-from-config"]
    assert payload["temperature"] == 0.2
    explicit = {"messages": [{"role": "user", "content": "x"}], "temperature": 0.7}
    assert fix_payload(explicit, temperature=0.2) == [] and explicit["temperature"] == 0.7


def test_auto_tool_choice_untouched():
    payload = {"messages": [{"role": "user", "content": "x"}], "tool_choice": "auto", "tools": []}
    assert fix_payload(payload) == []
    assert payload["tool_choice"] == "auto"


def test_shim_forwards_and_records():
    seen = []

    def respond(p):
        seen.append(p)
        return chat_reply("hello")

    with FakeLLM(respond) as upstream:
        shim = Shim(upstream.base_url).start()
        try:
            body = json.dumps(
                {"messages": [{"role": "system", "content": "a"}, {"role": "system", "content": "b"}, {"role": "user", "content": "q"}]}
            ).encode()
            req = urllib.request.Request(shim.base_url + "/chat/completions", data=body, headers={"Content-Type": "application/json"})
            reply = json.load(urllib.request.urlopen(req, timeout=10))
        finally:
            shim.stop()
    assert reply["choices"][0]["message"]["content"] == "hello"
    assert len(seen[0]["messages"]) == 2  # merged before reaching the model
    assert shim.calls[0].purpose == "chat" and shim.calls[0].fixes == ["merged-2-system"]


class R:
    def __init__(self, text):
        self.text = text


def test_reply_text_strips_envelope():
    assert reply_text(R("openminion: {\"a\": 1}")) == '{"a": 1}'
    assert reply_text(R("plain answer")) == "plain answer"


def test_parse_json_tolerates_fences_and_prose():
    text = 'Sure!\n```json\n{"items": [{"package": "p", "action": "replace", "reason": "r"}]}\n```'
    assert parse_json(text, AdviceList).items[0].action == "replace"
    assert parse_json("no json here", LicenseCalls) is None
    assert parse_json('{"items": [{"package": "p", "action": "explode"}]}', AdviceList) is None
