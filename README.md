# Clearance

**A license-clearance agent for Python projects, built on the OpenMinion SDK.**
Before you publish a project under MIT (or merge a PR that adds a dependency),
Clearance works out what you actually ship, decides each dependency's license
from evidence, flags anything that conflicts, and writes a `DEPENDENCIES.md`
you can commit. It writes the file only after you approve.

```
$ clearance check examples/linkcard
[   6.8s] inventory: 16 packages (8 direct); metadata names 13, 3 need the agent
[  67.4s]   prompt_toolkit: agent says MIT -> rejected (license text does not match the MIT fingerprint ...)
[  67.4s]   python-dateutil: agent says Apache-2.0 -> rejected (incomplete: the text also contains BSD-3-Clause terms; ...)
[ 146.2s]   prompt_toolkit: agent says BSD-3-Clause -> verified
[ 146.2s]   python-dateutil: agent says BSD-3-Clause -> rejected (incomplete: the text also contains Apache-2.0 terms; ...)
[ 187.2s] verdict: blocked (blocked 1, clear 10, conditions 3, review 2)
  +-- OpenMinion asks for approval ------------------------------
  | tool: write_disclosure({"filename": "DEPENDENCIES.md"})
  | approval id: SuVlahPP03XLUZ0TyMs4XVmhlGdPwFb3
  ...
  Allow once? [y/N] y
[ 352.9s] wrote DEPENDENCIES.md (56 lines)
```

This excerpt is from the recorded demo run (`receipts/demo/linkcard-agent-approved.json`).
The small model got prompt_toolkit wrong at first, and the checker caught it.
The retry got it right. python-dateutil is really `Apache-2.0 AND BSD-3-Clause`,
and the model never named both, so it went to review instead of being cleared
on a half-right answer.

- **Who it's for:** anyone about to publish a Python project. That includes
  Cortensor builders: every app in `cortensor/community-projects` must ship
  under MIT, and Clearance checks that your dependencies allow that.
- **Runs free and locally.** The demo uses Qwen3.5-2B on llama.cpp (CPU, no
  key, no account). Any OpenAI-compatible endpoint works.
- **Version:** 0.1.0, MIT license, built against `openminion==0.1.26`.
- **Video:** `docs/demo/clearance-demo.mp4`, a real recorded run with no
  narration. One correction: in its first, metadata-only scene the write
  prompt is headed "OpenMinion asks for approval", but that run used no agent
  (approval id `local`), so the prompt was Clearance's own. The CLI now labels
  that case "Clearance asks before writing". The agent run later in the video
  is a real OpenMinion approval.

## Contents

1. [The user story](#the-user-story)
2. [Quick start](#quick-start)
3. [How it works](#how-it-works)
4. [OpenMinion building blocks used](#openminion-building-blocks-used)
5. [Receipts: what a run really costs](#receipts-what-a-run-really-costs)
6. [The compatibility shim](#the-compatibility-shim)
7. [Configuration](#configuration)
8. [Tests and reproducing the findings](#tests-and-reproducing-the-findings)
9. [Limitations](#limitations)
10. [How this was built](#how-this-was-built)

Two separate write-ups go with this README:

- [BUILDING_BLOCKS_TESTED.md](BUILDING_BLOCKS_TESTED.md): 16 OpenMinion
  findings, each with a repro, the expected and actual result, the evidence and
  a suggested fix.
- [WHAT_WE_LEARNED.md](WHAT_WE_LEARNED.md): what we learned while building
  this.

## The user story

> *I maintain a small Python tool and want to publish it under MIT. It pulls
> in about 15 packages, most of them transitive. I don't know which licenses
> they use, and package metadata is often vague: "BSD License", a bare "GPL",
> or nothing at all. I want a disclosure file I can trust, and I want to know
> what to do about anything that conflicts.*

Here is what Clearance does for that maintainer:

1. **Inventory.** It reads `pyproject.toml` and `requirements*.txt`, then the
   installed metadata in the project's virtualenv. It resolves the transitive
   closure (with markers and extras evaluated), works out each package's scope
   (runtime, optional or dev), and finds which of your files import it.
2. **Evidence.** For each package it collects the `License-Expression` field,
   the `License` field, the trove classifiers, and the license file shipped in
   the wheel.
3. **Policy.** It decides what it can without a model: SPDX normalisation, the
   license family, and a verdict against your target license (MIT by
   default).
   - Permissive licenses are clear.
   - Weak copyleft is allowed, with conditions.
   - Strong copyleft is blocked unless the package is dev-only.
   - Anything else goes to review.
4. **Agent.** It uses the model only for what metadata can't settle, such as
   "BSD License" with no version or a bare "GPL". OpenMinion runs three
   bounded roles:
   - a **license-reader** subagent sees the head and tail of each license
     text, then names the license and quotes it. Clearance verifies every
     answer:
     - the quote must appear in the shipped text;
     - the text must match the named license's fingerprint;
     - the answer must account for every license the text contains.

     A wrong answer gets one retry on the same thread, with the reason it was
     rejected. The retry is sampled at temperature 0.8, so it is an
     independent second try rather than a repeat.
   - an **advisor** subagent picks one action per flagged package from a fixed
     list (`replace`, `make-optional`, `dev-only`, `ask-maintainer`,
     `keep-with-notice`, `legal-review`). Clearance vetoes actions the facts
     don't allow; `dev-only`, for example, is refused for a runtime dependency.
   - a **writer** agent must call `write_disclosure`. OpenMinion's action
     policy pauses that call for your approval, and Clearance shows you the
     file it would write. `forced_tools` is not enforced (F2), so if the
     writer ends without calling the tool, Clearance asks you directly.
     Either way, you decide.
5. **Outputs.**
   - `DEPENDENCIES.md`, with tables, obligations and suggested actions.
   - A receipt JSON for every run: every agent turn, every model call, and the
     verdict per package.
   - A cache of verified answers, so the next run asks the model only about
     new license texts.

The design rule: **deterministic code first, the model only for the leftovers,
and no model answer accepted without checking it against the evidence.** On
the example project, 13 of 16 packages are settled from metadata, so the agent
sees 3.

Clearance's own [`DEPENDENCIES.md`](DEPENDENCIES.md) was produced by
Clearance:
- 46 packages, one of which needed the agent (prompt_toolkit, verified as
  BSD-3-Clause);
- verdict: clear to ship;
- receipt: `receipts/dogfood/cortensor-entry-20261211T125741Z.json`.

## Quick start

### First run in a few minutes, no model needed

This path needs Python 3.11 and network access for the installs, but no
model, GPU or API key.

```bash
git clone https://github.com/CairnWorks-1/clearance-minion && cd clearance-minion
python3.11 -m venv .venv && .venv/bin/pip install -e ".[dev]"

# 1. Re-print the recorded agent run from its receipt (no model is called)
.venv/bin/clearance replay receipts/demo/linkcard-agent-approved.json

# 2. Reproduce one OpenMinion finding against the scripted server (about 10 s)
.venv/bin/python scripts/repro_findings.py --only F4

# 3. Run Clearance itself, metadata only, on the example project
python3.11 -m venv examples/linkcard/.venv
examples/linkcard/.venv/bin/pip install requests==2.32.5 chardet==5.2.0 Unidecode==1.4.0 \
  python-dateutil==2.9.0.post0 tabulate==0.9.0 prompt_toolkit==3.0.52 text-unidecode==1.3 yamllint==1.37.1
.venv/bin/clearance check examples/linkcard --no-agent --no-write
```

What to expect:
1. `replay` prints the four agent turns of the recorded demo: prompt_toolkit
   rejected as MIT, then verified as BSD-3-Clause on the retry, and the writer
   turn with its 5 model calls and `error_code=act_closure_unverified` (F3).
2. `--only F4` ends with `1/1 findings reproduced`.
3. `check --no-agent` ends with
   `verdict: blocked (blocked 1, clear 9, conditions 3, review 3)`. The three
   packages in review are the ones the agent would read. Unidecode is GPL at
   runtime, so the verdict is blocked.

`replay` only re-displays a receipt from a real run; it is not a simulation
of the agent. To see the agent itself, use one of the paths below.

### One command

```bash
scripts/demo.sh
```

This creates `.venv`, installs Clearance, and installs the example project's
pinned dependencies into `examples/linkcard/.venv`. If nothing is serving on
port 8085, it starts the free local model with `scripts/local-model.sh`. That
script downloads llama.cpp b13171 and Qwen3.5-2B Q4_K_M (about 1.3 GB) once.
Then it runs `clearance check examples/linkcard`. The script needs Linux,
Python 3.11 or newer, and curl. It uses uv when installed, otherwise venv and
pip.

### Step by step

```bash
python3.11 -m venv .venv && .venv/bin/pip install -e ".[dev]"
scripts/local-model.sh &                       # or any OpenAI-compatible server
.venv/bin/clearance doctor                     # endpoint + OpenMinion config check
.venv/bin/clearance check path/to/your/project # asks before writing DEPENDENCIES.md
```

Useful flags for `clearance check`:

| Flag | Effect |
| --- | --- |
| `--no-agent` | metadata only, instant, no model calls |
| `--yes` / `--no-write` | answer the approval without prompting |
| `--strict` | exit 1 when the verdict is `blocked` or `needs review` (for CI) |
| `--env PATH` | read installed metadata from another virtualenv |
| `--online` | look up packages that are not installed on PyPI |
| `--receipts DIR` | write the run receipt to `DIR` |
| `--no-shim` | talk to the endpoint directly (reproduces findings F7 and F8) |
| `--json` | print the verdict counts as JSON |

`clearance replay RECEIPT` prints any receipt in `receipts/` (turns, model
calls, shim fixes and the packages that need attention) without a model.

### Other models

Clearance sets up a private OpenMinion home with `openminion setup --no-chat`,
so any preset OpenMinion supports can be used.

```bash
# Ollama
clearance check --base-url http://127.0.0.1:11434/v1 --model qwen3.5:2b
# any OpenAI-compatible server
clearance check --base-url https://host/v1 --model some-model   # key in OPENAI_COMPATIBLE_API_KEY
# environment defaults
export CLEARANCE_BASE_URL=... CLEARANCE_MODEL=... CLEARANCE_PROVIDER=...
```

Only llama.cpp with Qwen3.5-2B was tested end to end. We had no Cortensor
Portal access, so the `cortensor` preset is untested.

## How it works

```
clearance check <project>
│
├─ inventory.py   pyproject / requirements / installed dist-info
│                 -> packages, scope, transitive closure, import sites      (no model)
├─ evidence.py    License-Expression, License, classifiers, license file    (no model)
├─ spdx.py        normalise to SPDX, family, text fingerprints              (no model)
├─ policy.py      verdict vs target license, clearance.toml accept-list     (no model)
│
├─ agent.py       OpenMinion, only for what is still unresolved:
│    APIRuntime (one per run, owned by Clearance)
│    └─ Agent "clearance" (coordinator, session clearance-<project>)
│         ├─ subagent "license-reader"  -> JSON answer + quote
│         │     Clearance verifies: quote in text? fingerprint matches?
│         │     rejected -> one retry on the same thread_id, with the reason
│         ├─ subagent "advisor"         -> one action per flagged package
│         │     Clearance vetoes actions the facts do not allow
│         └─ Agent "clearance-writer"   tools=[write_disclosure], forced_tools
│               OpenMinion action policy -> approval_callback -> operator y/N
│
├─ report.py      DEPENDENCIES.md
├─ pipeline.py    orchestration, cache (name+version+sha256 of license text), receipts
└─ shim.py        in-process proxy: compatibility fixes + per-call log
```

Each turn has a narrow job. The reader and the advisor have no tools, and
their evidence is placed inline in the message. With this local model, each
of those turns takes 2 model calls and about a minute. Giving the reader a
`read_license` tool made each turn take 6 to 10 calls and up to 7 minutes
(see F1). The only tool in the system is the one that changes the world:
writing the file. That tool is exactly where OpenMinion's approval gate
belongs.

## OpenMinion building blocks used

| Building block | Where | Why |
| --- | --- | --- |
| `openminion setup --no-chat` with `OPENMINION_HOME` | `runtime.py` | a private, reproducible config per project; never touches `~/.openminion` |
| `APIRuntime.from_config_path` | `agent.py` | one runtime shared by all agents in a run (sessions, policy, telemetry) |
| `Agent(name, runtime, session_id, instructions)` | coordinator, writer | named roles in one session |
| `subagent(parent, name, instructions, timeout_seconds)` | license-reader, advisor | bounded roles that inherit the runtime |
| `Agent.run(..., thread_id=...)` | retry | the follow-up sees the first answer and the reason it was rejected |
| `@tool` (default `WRITE_SAFE`, not idempotent) | `write_disclosure` | a side effect that the action policy gates |
| `forced_tools=["write_disclosure"]` | writer | intended to guarantee the tool call; see F2 |
| `approval_callback(tool, args, approval_id)` | CLI | human-in-the-loop write, showing the approval id and a file preview |
| `AgentRunResult.metadata` (`llm_call_counts_by_purpose`, `brain_status`, `error_code`) and `.stats` | receipts | cost and failure accounting per turn |
| `TurnTimeoutError`, `ProviderError` | `agent.py` | a failed turn becomes "review" instead of a crash |

## Receipts: what a run really costs

Every run writes a receipt (`.clearance/receipts/` by default; examples are
in [`receipts/`](receipts/)). For each agent turn it records:

- run, session and thread ids;
- OpenMinion's `llm_call_counts_by_purpose`;
- every model call the shim saw: purpose, tokens, seconds, and fixes applied;
- the verification outcome.

The CLI prints the summary at the end of the run:

```
agent turns: 4, model calls: 11 (identify 60s/2 calls; identify-retry 79s/2 calls; advise 41s/2 calls; finalize 165s/5 calls)
```

That line is from the recorded demo run
(`receipts/demo/linkcard-agent-approved.json`). The writer turn makes one tool
call, but it costs 5 model calls: two act calls, one entry call, one freshness
classification and one closure judgment. A hosted provider would bill that as
a 5x multiplier. Measuring it is how we found F1.

## The compatibility shim

OpenMinion 0.1.26 and llama.cpp do not quite agree, so Clearance starts a tiny
proxy (`src/clearance/shim.py`, in-process, `127.0.0.1` only) between them.
It applies four fixes and logs every call:

1. It merges multiple `system` messages into one. Qwen3.5's chat template
   rejects a second system message with HTTP 500 (F7).
2. It sends a named `tool_choice` as `"required"` plus that one tool, because
   llama.cpp treats the named form like `auto` (F8).
3. It drops `memory_use_refs` from the closure-judge schema when it can only
   be invented (F4).
4. It sends the configured temperature, which OpenMinion leaves out (F15).

`--no-shim` turns it off, so each failure can be seen first-hand.

## Configuration

`clearance.toml` in the project root (optional):

```toml
[clearance]
target = "MIT"                     # the license you publish under

[[clearance.accept]]               # maintainer decisions, recorded in the report
package = "text-unidecode"
reason = "Artistic-1.0 reviewed by maintainer; used unmodified"
```

## Tests and reproducing the findings

```bash
.venv/bin/python -m pytest -q                         # 74 tests, about 1 min, no network, no model
.venv/bin/python scripts/repro_findings.py            # 15 OpenMinion checks, about 1 min, offline
.venv/bin/python scripts/repro_findings.py --only F4  # a single finding, about 10 s
```

The suite has two layers:

- **Unit tests:** SPDX normalisation, fingerprints, verification, the policy,
  the advice veto, the shim's payload fixes, and inventory against synthetic
  dist-info trees.
- **End-to-end tests:** the real OpenMinion runtime driven by a scripted
  OpenAI-compatible server (`tests/fake_llm.py`). They cover the identify
  turn, a rejection and the retry on the same thread (sampled at a higher
  temperature), the advice veto, the approved write, the denied write, the
  cache on rerun (including "needs a human"), a writer that never calls its
  tool, and a model that calls the write tool twice.

`scripts/repro_findings.py` uses the same scripted server to reproduce
findings F1–F13, F15 and F16 deterministically, without printing host paths.
Each check prints `expected:` and `observed:`, and a full run ends with
`15/15 findings reproduced`. For F8 the script shows only OpenMinion's half
(the named `tool_choice`); llama.cpp ignoring it needs a real server. F14
needs a real model; its evidence is in the receipts.

## Limitations

- **Python only.** It needs the project's installed environment, or
  `--online` for a PyPI metadata lookup.
- **Text limits.** The model sees about 900 characters of each license text
  (its head and tail), and verification reads the first 8000.
- **Fingerprint coverage.** The table covers about 15 common licenses. Others
  (for example Artistic-1.0) are sent to a human by design.
- **A small model is slow and sometimes wrong.** On a CPU, an agent run on
  the example takes about 5 minutes. Qwen3.5-2B mislabels licenses, which is
  why every answer is checked; a wrong answer ends in "review", never in a
  wrong "clear". With a larger hosted model the same code runs in seconds.
- **Not legal advice.** The output is an engineering aid for deciding what
  needs a human.

## How this was built

**AI-assisted development.** Clearance was built by an AI coding agent working
for the Cairn Works studio, as the hackathon rules allow. Every result shown
in this repository is from a real run:

- the video;
- the receipts;
- the output quoted in these documents.

The scripted test server is used only by the tests and by
`scripts/repro_findings.py`, and both say so. The maintainers can explain and
demonstrate everything here.

## License

MIT. See [LICENSE](LICENSE).
