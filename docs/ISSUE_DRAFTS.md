# Issue drafts for OpenMinion (not filed)

These are ready-to-file drafts for the findings that had no matching issue
when we searched `openminion/openminion` on 2026-12-11. We searched again on
2026-12-12 (all 343 issues and 758 pull requests, open and closed, titles and
bodies) and still found no duplicate for any draft below. 0.1.26 was still
the latest release, and the quoted source lines were unchanged on `main`. They follow the format
the hackathon asks for: version and environment, repro, expected and actual,
impact, and logs.

Before filing any of them, search again for duplicates. Do not add host paths,
keys or account names to the logs.

**Common environment.**
- `openminion==0.1.26` (PyPI) on Python 3.11 and Linux.
- Preset `custom-openai-compatible` with `tool_call_strategy: hybrid`.
- Model: llama.cpp b13171 serving Qwen3.5-2B Q4_K_M with `--jinja`, or the
  scripted server from this repo.
- Repro script: `scripts/repro_findings.py` in the Clearance repo, which runs
  offline in about 1 minute. `--only <id>` runs one check (about 10 s), for
  example `--only F4`.

## 1. An invalid `memory_use_refs` entry voids a valid closure verdict

**Title:** brain: closure judge's invented `memory_use_refs` voids a valid `satisfied/close` verdict (turn ends `act_closure_unverified`)

**Repro.**
1. Use an `Agent` with one READ_ONLY tool. `runtime.memory_enabled` can be
   either value.
2. The model calls the tool, then the closure judge answers:
   ```json
   {"satisfied": true, "next_action": "close", "final_answer": "The license is MIT.",
    "memory_use_refs": [{"record_id": "mem-1", "use_kind": "used", "producer_kind": "model", "producer_id": "x"}]}
   ```
   `mem-1` does not exist; no memory was retrieved this turn.
3. See the `[F3/F4]` check in `scripts/repro_findings.py`.

**Expected.** The unknown reference is dropped (or logged) and the verdict
stands.

**Actual.**
- `_validate_closure_memory_use_refs`
  (`modules/brain/execution/runtime/closure/evaluator.py:374`) raises "judge
  memory use references unavailable memory".
- The turn returns `metadata.error_code="act_closure_unverified"` and
  `error_details={"closure_reason_code": "closure_judge_exception"}`, with the
  text "[act] closure judgment unavailable; turn marked unverified".

**Real model.** Qwen3.5-2B filled the field with `{"record_id": "openminion",
...}` on a turn that used no memory. Its verdict and final answer were
correct, but the turn failed. The schema offers the field even when there are
no memory records to cite.

**Impact.** For small or local models this is the most common way a correct
turn fails. It is the same class as #925 (an invalid optional field voids a
valid verdict). The open fix for #925, PR #996, deliberately keeps
`memory_use_refs` validation strict, and failing closed on a judge error is
intended (PR #906). So the schema-side fix below is the one that keeps
fail-closed intact.

**Suggested fix.**
- Leave `memory_use_refs` out of the judge schema when the turn retrieved no
  memory.
- Or drop unknown references with a warning instead of raising.

## 2. The same approval-gated tool call is approved twice in one turn

**Title:** policy/brain: after a closure verdict of `close`, the turn resumes and re-requests approval for an already-executed WRITE_SAFE call

**Environment.** Real run with Qwen3.5-2B on llama.cpp. We have not scripted
the exact sequence.

**What happened.** The writer agent was configured as
`Agent(tools=[write_disclosure], forced_tools=["write_disclosure"])`, where
`write_disclosure` is a default `@tool` (WRITE_SAFE, not idempotent), and it
was run with `approval_callback`.

| Model call | What happened |
| --- | --- |
| 7 | The model calls `write_disclosure({"filename": "DEPENDENCIES.md"})`. `approval_callback(..., approval_id="I4Buv3ll…")` returns True, and the tool runs. |
| 9 | The model repeats the identical call. The duplicate-batch guard suppresses it (good) and forces a final answer. |
| 11 | The closure judge returns `satisfied: true, next_action: "close"` with `mutation_claimed: true`. |
| 12 | The turn continues anyway. The model calls `write_disclosure` again, and `approval_callback(..., approval_id="MfaLn3x1…")` is called a second time. |
| 16 | A second closure judgment ends the turn. |

**Expected.** One approval per distinct tool call (same tool, same arguments)
per turn, or the turn closes after the `close` verdict.

**Impact.** The operator is asked twice for one action. For a
non-idempotent tool (sending a message or a payment), a second "yes"
repeats the side effect.

**Evidence.** The Clearance repo, `receipts/dogfood/cortensor-entry-20261211T120640Z.json`, writer turn:
every model call with its purpose, latency and fixes.

## 3. The duplicate-batch guard's final answer omits the agent's instructions

**Title:** loop: duplicate-batch forced final answer is generated without the agent's instructions or output contract

**Repro.**
1. Use `Agent(instructions="You are LICENSE-READER-7. ...", tools=[read_license])`.
2. The model calls `read_license` twice with identical arguments.
3. See the `[F16]` check.

**Actual.**
- `modules/brain/loop/tools/duplicate_batch.py:281` sends a forced
  final-answer request: "You have repeated an identical successful tool
  batch… Use only the tool evidence below".
- It carries about 1.1k characters: the user's request and the tool results.
- The agent's instructions are not included (the marker `LICENSE-READER-7`
  is absent), and neither is the output format.

**Real model.**
- The forced call (282 prompt tokens) answered "This project requires no
  external dependencies. All functionality is implemented via standard
  Python libraries…".
- The tool had just written a file listing 46 dependencies.
- The closure judge copied the invented sentence into `final_answer`.

**Impact.** The guard stops loops, but the answer it produces is written
without the context that keeps it correct, and the judge accepts it. #660
(closed) fixed user steering for this path; the agent's own instructions are
still missing.

**Suggested fix.**
- Include the agent's instructions and the `output_type` contract in the
  forced prompt.
- Or reuse the last valid assistant answer.

## 4. The pinned prompt forbids "license information" for every agent

**Title:** prompting: TOOL_RESULT_FORMAT_TEXT tells every agent "Never expose raw JSON … or license information", contradicting output_type and app instructions

**Where.** `modules/prompting/identity.py:24`, appended unconditionally by
`PinnedPrefixBuilder.build` (`modules/context/prefix.py`). It reaches 9 of 10
requests in a tool turn.

**Impact.**
- `Agent(output_type=...)` needs raw JSON.
- License and compliance agents need license information.
- The same block also says "web.search: … cite the source", while the
  sentence before it forbids source URLs.
- Small models follow the hidden prefix over the visible instructions.

**Suggested fix.**
- Treat the block as part of the default identity, replaced by
  `Agent(instructions=...)`.
- Or omit it when `output_type` is set.

## 5. Tool turns describe the whole runtime and the host's paths

**Title:** context: tool-capable requests list all runtime tools (`enabled_tools`, 38 names) and absolute `cwd`/`workspace_root`, even for `Agent(tools=[one_tool])`

**Repro.** The `[F12]` check: `Agent(tools=[read_license])`. Every tool-turn
system prompt carries a "Runtime Grounding" block:

```
cwd: <absolute host path>
workspace_root: <absolute host path>
enabled_tools: agent.get, agent.list, browser, ..., exec.run, ..., git.commit, ...
```

**Impact.**
- Prompt size: related to #1074.
- The model reads about tools it cannot call.
- Local usernames and directory layouts go to whichever provider is
  configured.

**Suggested fix.**
- List only the tools offered for the agent.
- Make host paths opt-in, or send them relative.

## 6. A local-server compatibility profile for llama.cpp

**Title:** llm(openai-compat): add a llama.cpp/local profile (single system message, `required` instead of named tool_choice, finite max_tokens)

**Problems found with llama.cpp and Qwen3.5 (`--jinja`).**
- Requests carry up to 2 `system` messages. The Qwen3.5 template returns HTTP
  500 "System message must be at the beginning". (The Gemini variant was
  #347; PR #351 merges system messages for Gemini only.)
- A named `tool_choice` for `submit_output` is treated like `auto`, so small
  models answer in prose and internal structured calls fail. `"required"` is
  grammar-enforced.
- The `custom-openai-compatible` preset ships `max_tokens: 0`, which means no
  cap, and loops ran past 2,000 tokens.

**Suggested fix.** `resolve_openai_request_compat` already selects profiles for
the Cortensor Portal and MiniMax. A `llama_cpp` or local profile would:
- merge system messages;
- send `"required"` with the tool list narrowed to the single named tool;
- default `max_tokens` to a finite value.

Clearance's `src/clearance/shim.py` implements exactly this as a proxy, and
real runs succeed with it.
