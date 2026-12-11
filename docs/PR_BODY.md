## Clearance: a license-clearance agent for Python projects (OpenMinion 0.1.26)

**Links**

- **Public repo:** https://github.com/CairnWorks-1/clearance-minion
- **Demo video:** VIDEO_URL. A real run, 1–5 minutes, with captions and no
  narration. Model waits are cut and labelled.
- **DoraHacks BUIDL:** BUIDL_URL
- **Folder:** `apps/clearance-minion/` (MIT, v0.1.0, `openminion==0.1.26`)

### What it does

Before you publish a Python project under MIT, Clearance does four things:

1. It works out what you actually ship: declared dependencies, the transitive
   closure from installed metadata, scopes, and import sites.
2. It decides each dependency's license from evidence.
3. It flags conflicts with your target license.
4. It writes `DEPENDENCIES.md`, but only after you approve.

Every app in this repo must ship under MIT, and Clearance checks that your
dependencies allow it.

```bash
scripts/demo.sh            # one command: venvs + free local model (llama.cpp, Qwen3.5-2B) + run on the example
clearance check <project>  # or on your own project; --no-agent for a metadata-only check
```

### OpenMinion SDK workflow

Deterministic code settles everything metadata can. On the example, 13 of 16
packages are settled that way. OpenMinion handles only the rest:

| Step | OpenMinion | Application check |
| --- | --- | --- |
| Identify | `subagent(parent, name="license-reader")`, evidence inline, JSON reply | the quote must be in the shipped text; the text must match the named license's fingerprint, completely; otherwise one retry on the same `thread_id` with the reason |
| Advise | `subagent(parent, name="advisor")`, fixed list of actions | actions the facts don't allow are vetoed (for example `dev-only` on a runtime dependency) |
| Write | `Agent(tools=[write_disclosure], forced_tools=[...])` plus `approval_callback` | the operator sees the approval id and a file preview; repeat writes are denied |

All agents share one `APIRuntime` and session. Every run writes a receipt
covering each agent turn and each model call (purpose, tokens, latency) and
OpenMinion's `llm_call_counts_by_purpose`. A built-in shim makes llama.cpp
work with OpenMinion and logs what it changed.

### Building Blocks Tested (summary)

There are 16 findings, in `BUILDING_BLOCKS_TESTED.md`.
- 10 had no matching upstream issue when we searched on 2026-12-11 and
  again on 2026-12-12.
- 15 offline checks in `scripts/repro_findings.py` (about 1 minute, or
  `--only F4` for one) cover 15 of the 16. F8's check covers only the
  OpenMinion half; F14 needs a real model, and its evidence is a receipt.

Highlights:

- **F4.** An invented closure `memory_use_refs` entry voids a valid
  `satisfied/close` verdict, and the turn ends `act_closure_unverified`.
- **F14.** After the judge said `close`, the turn resumed and asked to
  approve the same WRITE_SAFE call a second time.
- **F16.** The duplicate-batch guard composes the final answer without the
  agent's instructions. In a real run it invented "This project requires no
  external dependencies".
- **F5.** The pinned prompt tells every agent "Never expose … license
  information".
- **F12.** Tool turns list all 38 runtime tools plus the host's absolute
  paths.
- **F7, F8, F9.** OpenMinion has no llama.cpp profile: multiple system
  messages, named `tool_choice`, and `max_tokens: 0`.
- **Known issues confirmed with new evidence:** `forced_tools` (#724, #909),
  error-as-text (#1021), the `openminion:` prefix (#1022), temperature (#1081),
  and call amplification (#777: one tool turn costs 6–10 model calls).

### What We Learned (summary)

- Spend the model only where judgment is needed.
- Never accept a model answer you can check.
- "Completed" is not "succeeded", so check `brain_status` and the side
  effect itself.
- Log at the HTTP layer at least once.
- Small models punish hidden prompt prefixes.
- Human approval needs memory per tool call.

Details are in `WHAT_WE_LEARNED.md`.

### Checklist

- [x] Public source repo and a README with setup and run instructions
- [x] OpenMinion SDK workflow explained (README, "How it works" and "OpenMinion building blocks used")
- [x] One working example (`examples/linkcard`) and a 1–5 minute demo video of a real model-backed run
- [x] Building Blocks Tested note (`BUILDING_BLOCKS_TESTED.md`)
- [x] What We Learned note (`WHAT_WE_LEARNED.md`)
- [x] `README.md`, `STATUS.md`, `RELEASE.md`, `PROJECTS.yml`, MIT `LICENSE.md`
- [x] 74 tests: unit tests, CLI replay tests and end-to-end runs through the real OpenMinion runtime against a scripted model server
- [x] No-model first run: `clearance replay receipts/demo/linkcard-agent-approved.json` re-prints the recorded agent run

**AI-assisted development:** this project was built by an AI coding agent
for the Cairn Works studio, as the hackathon rules allow. All demo output and
receipts come from real runs. The scripted server is used only by the tests
and the repro script, and both say so.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
