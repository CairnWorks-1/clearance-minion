# Release Notes – Clearance

## v0.1.0 – 2026-12-11

First release, for Cortensor Hackathon #5.

- `clearance check`: deterministic inventory (pyproject, requirements,
  installed metadata, transitive closure, import sites), SPDX normalisation,
  and a policy against the target license (`clearance.toml`).
- OpenMinion agent turns:
  - **license-reader** subagent, which sees the head and tail of each license
    text. Its answers are verified (quote, fingerprint, completeness), and a
    rejected answer gets one retry on the same thread with the reason, sampled
    at temperature 0.8.
  - **advisor** subagent, picking from a fixed list of actions, with
    application vetoes.
  - **writer** agent with the `write_disclosure` tool, gated by OpenMinion's
    approval. Repeat calls are denied, and if the writer never calls the tool,
    the operator is asked directly.
- `DEPENDENCIES.md` report, per-run receipts (every turn and model call), and
  a cache keyed by the license text hash (verified answers and "needs a human"
  decisions).
- A built-in compatibility shim for llama.cpp and other local servers:
  - merges system messages;
  - sends named `tool_choice` as `"required"`;
  - drops the invented closure memory refs;
  - sends the configured temperature.
- `clearance doctor`, `scripts/local-model.sh` (free local model) and
  `scripts/demo.sh` (one command).
- `scripts/repro_findings.py`: offline reproduction of the OpenMinion findings
  in BUILDING_BLOCKS_TESTED.md; `--only F4` runs a single check.
- `clearance replay <receipt>`: re-prints a recorded run (turns, model calls,
  shim fixes, packages needing attention) without a model.
- The write prompt says "Clearance asks before writing" when no OpenMinion
  approval is involved (`--no-agent`, or the writer never called its tool).
