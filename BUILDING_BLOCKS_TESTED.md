# Building Blocks Tested

These are the OpenMinion 0.1.26 building blocks Clearance relies on, how we
tested each one, and what we found.

**Setup.** OpenMinion 0.1.26 (PyPI) with the `custom-openai-compatible`
preset (`tool_call_strategy: hybrid`) and Python 3.11.

**Models.**
- Real runs used Qwen3.5-2B Q4_K_M on llama.cpp b13171 (CPU, `--jinja`).
- Deterministic repros used a scripted OpenAI-compatible server
  (`tests/fake_llm.py`).

**Reproduce everything offline:**

```bash
.venv/bin/python scripts/repro_findings.py            # 15 checks, about 1 minute, no model needed
.venv/bin/python scripts/repro_findings.py --only F4  # one finding, about 10 seconds
```

The script prints `expected:` and `observed:` for each check and ends with
`15/15 findings reproduced` on `openminion==0.1.26`. If a later OpenMinion
fixes something, that check prints `not reproduced` instead.

Each finding below gives a severity, a minimal repro command, the expected
and actual result, the evidence (a script check or a real-run receipt in
`receipts/`), the impact, and a suggested fix. Source paths are relative to
`openminion/` in the 0.1.26 wheel (still the latest PyPI release on
2026-12-12; the quoted lines are unchanged on `main` as of that date).

**Severity** is our judgement of the impact on an SDK user:
- **high:** a correct turn fails, or a failure is reported as success;
- **medium:** wrong or unsafe behaviour with a workaround, or a provider that
  does not work without one;
- **low:** an API wart or a telemetry gap.

## Summary

| # | Finding | Area | Severity | Repro | Upstream (searched 2026-12-11, rechecked 2026-12-12) |
| --- | --- | --- | --- | --- | --- |
| F1 | One `Agent.run` with one tool makes 10 model calls | runtime cost | high | script; receipts | related: #777, #1074 |
| F2 | `forced_tools` does not force the tool | Agent API | high | script | known: #724 (Ollama), #909; confirmed here on custom-openai-compatible |
| F3 | Runtime errors come back as successful runs | Agent API | high | script; receipts/early | known: #1021 |
| F4 | An invented `memory_use_refs` entry fails the whole turn | closure judge | high | script; receipts/early | **new** (sibling of #925; open PR #996 keeps this field strict) |
| F5 | The built-in prompt forbids "license information" | prompting | medium | script | **new** |
| F6 | `result.text` starts with the default agent's name | Agent API | low | script | known: #1022, #567 |
| F7 | Several `system` messages per request | provider compat | medium | script; `--no-shim` | **new** for llama.cpp/Qwen (Gemini variant #347 fixed by #351, Gemini only) |
| F8 | Named `tool_choice` is not honoured by llama.cpp | provider compat | medium | script (OpenMinion half); `--no-shim` | **new** (related: #909, #900) |
| F9 | The custom preset ships `max_tokens: 0` (no cap) | config | medium | script | **new** (related: #898) |
| F10 | `subagent()` does not mirror `Agent()` | Agent API | low | script | **new** |
| F11 | `metadata["model"]` is `"brain-orchestrator"` | telemetry | low | script | **new** |
| F12 | Tool turns list all 38 runtime tools and host paths | prompting | medium | script | **new** (related: #644, #1074) |
| F13 | `task_update` is injected into user tool schemas | tools | low | script | related: #900, #719, #895 |
| F14 | The same side-effecting call is approved twice in one turn | approvals | medium | receipts/dogfood | **new** |
| F15 | The configured temperature is never sent | provider config | medium | script | known: #1081 |
| F16 | The repeat guard writes the final answer without the agent's instructions | loop | medium | script; receipts/dogfood | **new** variant (related: #660, closed) |

Of the 16 findings, 10 had no matching OpenMinion issue when we searched on
2026-12-11. We searched again on 2026-12-12: the titles and bodies of all 343
issues and 758 pull requests in `openminion/openminion` (open and closed), for
the key strings of each finding (for example `memory_use_refs`,
`license information`, `brain-orchestrator`, `max_tokens`, `enabled_tools`,
`duplicate_batch`, `task_update`, `tool_choice`). The count of 10 still holds.
The other 6 are known; for those, the table credits the existing report and
adds what this work contributes (a new provider, a repro or real-model
evidence). "Related" means an adjacent report, not a duplicate. Ready-to-file drafts for the most important new
findings are in [docs/ISSUE_DRAFTS.md](docs/ISSUE_DRAFTS.md).

What worked well is listed at the end.

## F1. One `Agent.run` with one tool makes 10 model calls

**Upstream:** related: #777, #1074.

**Severity:** high. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F1`.

**Repro.**
- `Agent(tools=[read_license], output_type=LicenseAnswer)`, one message.
- The model calls the tool once, then answers.
- See the `[F1]` check in `scripts/repro_findings.py`.

**Expected.** About 2 model calls: one tool call and one answer.

**Actual.** 10 model calls, carrying 83,523 prompt characters in total.
- OpenMinion's own counters: `{"entry": 2, "act": 3, "freshness_classify": 1, "judge": 3, "reflect": 1}`.
- By request schema: `tools:read_license` ×4, plus one call each for `FreshnessContract`, `FinalizationStatus`, `ClosureJudgment` and `UserMessageCandidateReport`, plus `_ClosureFinalAnswerRepair` ×2.
- A turn with no tools makes 3 calls, or 2 with `runtime.memory_enabled=false`.

**Real-model evidence.**
- `receipts/linkcard-run4.json`: the writer turn makes 6 model calls for one tool call (`act 2, entry 2, freshness_classify 1, judge 1`) and takes 125 s.
- `receipts/demo/linkcard-agent-approved.json` (the recorded demo): 5 calls and 165 s for the same turn.
- `receipts/dogfood/cortensor-entry-20261211T120640Z.json`: the same turn makes 10 calls and takes 226 s.
- In an earlier design the license reader had a `read_license` tool. That took
  up to 7.5 minutes per turn on CPU and often ended in "closure judgment
  unavailable", so Clearance moved the evidence inline and kept tools only
  where a side effect needs a gate.

**Impact.**
- Latency and cost scale by 3–10x per turn, which is hard to see from the
  public API.
- Small and local models fail more often, because every internal call is
  another chance to produce bad JSON.
- On hosted providers it multiplies the bill.

**Suggestion.**
- Document the call budget per turn type.
- Expose a "lean" profile (no freshness classification for local-only
  answers, one judge pass, no reflect) through `Agent(...)` or the config.
- Surface `llm_call_counts_by_purpose` in `AgentRunResult.stats`. It is
  excellent and should be easy to find.

## F2. `forced_tools` does not force the tool

**Upstream:** known: #724 (Ollama), #909; confirmed here on custom-openai-compatible.

**Severity:** high. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F2`.

**Repro.**
- `Agent(tools=[read_license], forced_tools=["read_license"])`.
- The scripted model answers in plain text and never calls the tool.
- See the `[F2]` check.

**Expected.**
- The first request carries `tool_choice` naming `read_license` (or
  `"required"`).
- Or the run fails because the forced tool was never called.

**Actual.**
- Every application request is sent with `tool_choice: "auto"`.
- The run completes (`run_state="completed"`, `stats.tool_calls=0`) and the
  text answer is returned as if all were well.
- `api/agent.py` puts `forced_tools` in the payload, but nothing downstream
  enforces it for this provider.

**Impact.** Code that relies on a "verifiable first tool call" silently gets a
model-written answer instead. In Clearance, the writer agent could claim it
wrote the disclosure without calling the tool. Clearance therefore checks the
tool's own `written` flag rather than trusting the reply.

**Suggestion.**
- Map `forced_tools` to `tool_choice` on the first act request (named, or
  `"required"` with the tool list narrowed).
- After the turn, raise or set a status if a forced tool was not called.

## F3. Runtime errors come back as successful runs

**Upstream:** known: #1021.

**Severity:** high. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F3,F3b`.

**Repro.** Make the closure judge fail (F4 is one way). See the `[F3/F4]`
check.

**Expected.** `Agent.run` raises a typed error, or `run_state` reports a
failure.

**Actual.**
- No exception is raised.
- `run_state="completed"`.
- `text="openminion: [act] closure judgment unavailable; turn marked unverified"`.
- The real signal appears only in `metadata`: `brain_status="error"`,
  `error_code="act_closure_unverified"`, and
  `error_details={"closure_reason_code": "closure_judge_exception"}`.
- With `output_type`, the same failure surfaces as `AgentOutputValidationError`
  ("Invalid JSON"), because the error sentence is parsed as the answer. A
  valid answer the model already gave is thrown away. See the `[F3b]` check.

**Real-model evidence.**
- `receipts/early/linkcard-run1..3.json`: in all three early runs the writer
  turn ended `runtime-error:act_closure_unverified (file was written before
  the error)`. The tool ran, then the turn was reported as unverified.
- The recorded demo (`receipts/demo/linkcard-agent-approved.json`) shows the
  same thing for a different reason. The closure judge's grammar-constrained
  reply repeated the `"final_answer"` key until `max_tokens`
  (`finish_reason: "length"`), so it was invalid JSON. The operator had
  approved the write and the file existed, but the turn was still reported as
  failed.
- A turn's status should distinguish "the action happened, verification
  failed" from "nothing happened".
- The full judgment schema (with `post_completion_critique`) is heavy for a
  2B model; related: #602, #925.

**Impact.** Callers that check `run_state` or catch exceptions treat a runtime
failure as an answer. Clearance checks `metadata["brain_status"]` after every
turn (`agent.py::_run`).

**Suggestion.**
- Raise a `RuntimeTurnError` carrying `error_code` and `details`, or set
  `run_state="failed"`.
- Add `AgentRunResult.ok`.

## F4. An invented `memory_use_refs` entry fails the whole turn

**Upstream:** new (sibling of #925; its open fix, PR #996, keeps `memory_use_refs` strict).

**Severity:** high. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F4`.

**Repro.** The closure judge returns `satisfied: true, next_action: "close"`
with a valid `final_answer`, plus one `memory_use_refs` entry for a record that
does not exist. See the `[F3/F4]` check.

**Expected.** The bad reference is dropped (with a warning) and the turn
closes.

**Actual.**
- `_validate_closure_memory_use_refs`
  (`modules/brain/execution/runtime/closure/evaluator.py:374`) raises
  "judge memory use references unavailable memory".
- The whole turn becomes `act_closure_unverified` (F3).
- The judge schema offers `memory_use_refs` even when the turn used no memory
  at all.

**Real-model evidence.** In real run 3 (pre-shim), Qwen3.5-2B's judge reply
was `{"satisfied":true,"next_action":"close","final_answer":"DEPENDENCIES.md
has been written successfully.","memory_use_refs":[{"record_id":
"openminion", ...}]}`. The answer is right, but the turn failed on an invented
reference.

**Impact.** This was the main reason real runs failed with the small model.

**Context.** Failing closed on a judge error is deliberate (PR #906), and the
open fix for the sibling bug, PR #996, keeps `memory_use_refs` validation
strict on purpose. So the fix we suggest first changes the schema, not the
validation.

**Suggestion.**
- Omit `memory_use_refs` from the judge schema when no memory was retrieved,
  so there is nothing to invent and fail-closed stays intact.
- Or ignore unknown references instead of failing the turn.
- Clearance's shim removes the property from the schema
  (`closure-schema-drop-memory-refs`). With that change, real runs 4 and
  later closed normally.

## F5. The built-in prompt forbids "license information"

**Upstream:** new.

**Severity:** medium. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F5`.

**Repro.** Inspect the system prompt of any request (the `[F5]` check). The
text is present in 9 of 10 requests.

**Expected.** No hidden content rule that contradicts the agent's own
instructions or `output_type`.

**Actual.** `modules/prompting/identity.py:24` (TOOL_RESULT_FORMAT_TEXT) says:

> Never expose raw JSON, provider metadata, source URLs, or license
> information in your response.

`PinnedPrefixBuilder` (`modules/context/prefix.py`) adds it to every agent's
prompt unconditionally.

**Impact.**
- It contradicts `output_type` (which needs raw JSON), any license or
  compliance agent (which needs license information), and its own
  `web.search` line ("cite the source").
- The model's instructions say one thing and the hidden prefix says another.
  Small models visibly hedged here: early runs echoed parts of the prompt
  instead of JSON.

**Suggestion.**
- Make the result-format guidance part of the default identity, which
  `Agent(instructions=...)` replaces.
- Or drop it when `output_type` is set or tools return structured data.

## F6. `result.text` starts with the default agent's name

**Upstream:** known: #1022, #567.

**Severity:** low. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F6`.

**Repro.** `Agent(name="license-reader")`; see the `[F6]` check.

**Expected.** No prefix, or `"license-reader: "`.

**Actual.**
- `text='openminion: {"spdx": ...}'`.
- The prefix is the configured default agent name, set in
  `services/brain/post_execution/postprocess_response.py::_agent_response_from_postprocess`.

**Impact.** Every caller that parses `text` must strip a prefix it did not ask
for. Clearance's `reply_text()` does this.

**Suggestion.** Keep the display prefix for chat channels, and return the bare
reply in `AgentRunResult.text`.

## F7. Several `system` messages per request

**Upstream:** new for llama.cpp/Qwen (Gemini variant: #347, fixed for Gemini only by PR #351).

**Severity:** medium. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F7` shows the extra system messages; the HTTP 500 needs `clearance check --no-shim` against llama.cpp serving Qwen3.5 with `--jinja`.

**Repro.** The `[F7]` check finds up to 2 system messages in one request. For
a real failure, run `clearance check --no-shim` against llama.cpp serving
Qwen3.5 with `--jinja`.

**Expected.** One leading system message, which strict chat templates
require.

**Actual.**
- The scripted check sees up to 2 system messages in one request.
- llama.cpp returns HTTP 500 "System message must be at the beginning" (from
  the model's chat template), and every turn fails.
- OpenMinion already merges system messages for Gemini (PR #351), but not
  for other OpenAI-compatible endpoints.

**Suggestion.** Merge system content into one leading message for
OpenAI-compatible providers. Many open-weight templates (Qwen, Llama-3
variants) are strict about this.

## F8. Named `tool_choice` is not honoured by llama.cpp

**Upstream:** new (related: #909, #900).

**Severity:** medium. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F8` shows the OpenMinion half (named `tool_choice` on internal calls); the llama.cpp half needs `clearance check --no-shim` against a real llama.cpp server.

**Repro.** Run `clearance check --no-shim` against llama.cpp. OpenMinion's
internal structured calls (`submit_output` for the freshness contract, the
closure judgment and others) send
`tool_choice: {"type":"function","function":{"name":"submit_output"}}`.

**Expected.** On a provider that enforces only `"required"`, the internal
structured call still gets the structured reply.

**Actual.**
- The `[F8]` check shows 6 of 10 requests in one tool turn send a named
  `tool_choice` (freshness contract, closure judgment and others).
- llama.cpp treats the named form like `auto`. The 2B model answers
in prose, so the internal call fails and the turn degrades. The receipts of
runs 1–2 show the resulting closure failures. `"required"` is enforced by
llama.cpp's grammar.

**Suggestion.**
- `request_compatibility.py` already has per-provider profiles
  (`force_single_required_tool` goes the other way for the Cortensor Portal).
- A `llama_cpp` or "generic local" profile could send `"required"` with the
  single tool, which is what Clearance's shim does
  (`named-tool-choice-to-required`).

## F9. The custom preset ships `max_tokens: 0` (no cap)

**Upstream:** new (related: #898).

**Severity:** medium. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F9`.

**Repro.** After `openminion setup --provider custom-openai-compatible`,
`providers.openai.max_tokens` is `0`, while other presets get 1024–4096. See
the `[F9]` check.

**Expected.** A finite cap, as the other presets have.

**Actual.** `providers.openai.max_tokens: 0`, which means no cap.

**Impact.** A small model that loops generates until the context is full. We
saw single calls of more than 2,000 tokens, several minutes each on CPU.

**Suggestion.** Default to a finite cap (for example 2048), as the other
presets do. Clearance sets 768.

## F10. `subagent()` does not mirror `Agent()`

**Upstream:** new.

**Severity:** low. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F10`.

**Repro.** The `[F10]` check compares signatures.

**Expected.** `subagent()` accepts `Agent`'s parameters, as its docstring
says ("Parameters mirror `Agent` for ergonomic parity").

**Actual.** `subagent()` (`api/handoff.py:250`) has no `forced_tools`, `session_id` or
`config_path`.

**Impact.** A bounded writer subagent with a forced tool is impossible, so
Clearance's writer is a sibling `Agent` that shares the runtime.

**Suggestion.** Accept `forced_tools` and `session_id`, or document why not.

## F11. `metadata["model"]` is `"brain-orchestrator"`

**Upstream:** new.

**Severity:** low. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F11`.

**Repro.** The `[F11]` check.

**Expected.** The served model id (`fake-model`, `qwen3.5-2b`).

**Actual.** `metadata["model"] == "brain-orchestrator"` in the script and on
every agent turn of every real-run receipt in `receipts/`.

**Impact.** Receipts and telemetry cannot attribute results to a model.
Clearance records the model from its own settings.

## F12. Tool turns list all 38 runtime tools and host paths

**Upstream:** new (related: #644, #1074).

**Severity:** medium. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F12`.

**Repro.** `Agent(tools=[read_license])`; inspect the system prompt of a tool
turn (the `[F12]` check).

**Expected.** Only the tools offered to this agent, and no host paths.

**Actual.**
- A "Runtime Grounding" block lists `enabled_tools: agent.get, agent.list,
  browser, code.grep, code.patch, ..., exec.run, ..., git.commit, ...`
  (38 names). Only `read_license` is offered as a function.
- It also includes the absolute `cwd` and `workspace_root` of the host.
- Real-run dumps show the same on every tool-capable request.

**Impact.**
- **Prompt bloat.** Thousands of characters on every tool request, which
  matters for small context windows and for billing.
- **Confusion.** The model reads about tools it cannot call.
- **Data minimisation.** Local usernames and directory layouts are sent to
  whichever provider is configured.

**Suggestion.**
- List only the tools actually offered for this agent.
- Make host paths opt-in, or send them relative.

## F13. `task_update` is injected into user tool schemas

**Upstream:** related: #900, #719, #895.

**Severity:** low. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F13`.

**Repro.** The `[F13]` check.

**Expected.** The tool schema the application wrote: `read_license` with
only `package`.

**Actual.** The schema of the user tool `read_license` arrives at the model
with properties `['package', 'task_update']`. The added object is large and
nested.

**Impact.** It costs tokens, and small models sometimes fill it in. The
application's tool schema is no longer what the application wrote.

**Suggestion.** Carry task updates in a separate internal tool, or only on
turns that have a CURRENT TASK clarification.

**Real-model impact.** In `receipts/take1/linkcard-agent-denied.json`
(model call 7 in `receipts/take1/model-calls.jsonl`), Qwen3.5-2B called
`write_disclosure({"filename": "DEPENDENCIES.md", "task_update": {"operation":
"start", "expected_revision": 0, "user_quote": "Write DEPENDENCIES.md now"}})`.
OpenMinion's task preflight then discarded the tool call. The turn ended with
the canned reply "I could not safely update the task conditions. Please
restate the current task and its required conditions", and no approval was
requested. This matches #719 and #895. Clearance now notices a writer turn
that never asked for approval and asks the operator directly.

## F14. The same side-effecting call is approved twice in one turn

**Upstream:** new.

**Severity:** medium. **Minimal repro:** no script (needs a real model); evidence is in the receipt named below.

**Evidence.** A real run with Qwen3.5-2B (`receipts/dogfood/cortensor-entry-20261211T120640Z.json`, writer turn,
model calls 7–16). This needs a real model; we could not script the exact
sequence.

**What happened.**
1. The model calls `write_disclosure`.
2. OpenMinion pauses for approval (approval id `I4Buv3ll…`); the operator
   approves; the file is written.
3. The model repeats the identical call. The repeat guard catches it (good)
   and forces a final answer (see F16).
4. The closure judge returns `satisfied: true, next_action: "close"` with
   `mutation_claimed: true`.
5. The turn continues anyway. The model calls `write_disclosure` again, and
   OpenMinion asks to approve it a second time (approval id `MfaLn3x1…`).

**Expected.** The approval is remembered per tool call (same tool, same
arguments) for the rest of the turn, or the turn closes after the judge says
`close`.

**Impact.** Operators get asked twice for one action. With a non-idempotent
tool (sending a message or a payment) a second "yes" repeats the side effect.

**Clearance workaround.** `agent.py::write_once` denies a repeat without
asking once the file is written. It is tested in
`tests/test_agent_integration.py`.

## F15. The configured temperature is never sent

**Upstream:** known: #1081.

**Severity:** medium. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F15`.

**Repro.** `openminion setup` writes `providers.openai.temperature: 0.2`.

**Expected.** Requests carry `temperature: 0.2`.

**Actual.** The `[F15]` check finds no `temperature` field in any of 59
requests, and the real llama.cpp request dumps agree.

**Impact.** The server's own default applies (0.8 for llama.cpp). Runs are
less repeatable than the config suggests.

**Where.**
- `modules/llm/config.py` reads `provider_cfg.temperature` into
  `GenerationDefaults`.
- But `apply_openai_completion_options` (`request_compatibility.py`) only
  sends `request.temperature`, which arrives as `None`.

**Suggestion.** Fall back to the provider's configured temperature when the
request has none. Clearance's shim adds it (`temperature-from-config`).

## F16. The repeat guard writes the final answer without the agent's instructions

**Upstream:** new variant (related: #660, closed).

**Severity:** medium. **Minimal repro:** `.venv/bin/python scripts/repro_findings.py --only F16`.

**Repro.**
- The scripted model calls the same tool twice with identical arguments.
- `modules/brain/loop/tools/duplicate_batch.py:281` then issues a forced
  final-answer call ("You have repeated an identical successful tool batch…
  Use only the tool evidence below").
- See the `[F16]` check.

**Expected.** The forced final-answer call keeps the agent's instructions and
output format.

**Actual.** That call carries the user's message and the tool results
(about 1.1k characters). It leaves out the agent's own instructions and
output format: the `[F16]` check plants a marker in the instructions and does
not find it.

**Real-model evidence.**
- `receipts/dogfood/cortensor-entry-20261211T120640Z.json`, writer turn, model call 10: the forced call (282 prompt
  tokens) produced "This project requires no external dependencies. All
  functionality is implemented via standard Python libraries…". That is false;
  the file lists 46 dependencies.
- The closure judge then copied that sentence into `final_answer` (call 11).

**Impact.** The guard prevents loops (good), but the "final" answer it
produces is written without the context that would keep it correct, and the
judge accepts it.

**Suggestion.**
- Include the agent's instructions and `output_type` contract in the forced
  final-answer prompt.
- Or reuse the last valid assistant answer when one exists.

## What worked well

- **Approval flow.** `approval_callback(tool, args, approval_id)` paused the
  `WRITE_SAFE` tool every time, and denial was respected: in the denied run no
  file was written. The approval id makes receipts auditable.
- **Duplicate suppression within a loop.** An identical repeated call inside
  one act loop was executed once and approved once (tested in
  `test_repeated_identical_write_in_one_loop_is_deduplicated_by_openminion`).
- **Threads.** `Agent.run(thread_id=...)` gave the retry turn the earlier
  answer and the rejection reason. The model corrected itself in real run 4
  (MIT, rejected, then BSD-3-Clause, verified).
- **Subagents.** `subagent()` produced cheap, bounded roles that share the
  parent's runtime and session.
- **Isolated homes.** `openminion setup --no-chat` with `OPENMINION_HOME`
  made per-project configs reproducible without touching `~/.openminion`.
- **Diagnostics.** `metadata["llm_call_counts_by_purpose"]` made F1
  measurable from the public API.
