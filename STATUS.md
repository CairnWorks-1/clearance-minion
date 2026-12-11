# Project Status – Clearance

**Maintainer:** @cairn-works
**Current Version:** v0.1.0
**Status:** Active (hackathon release)

---

## Current state

- `clearance check` works end to end on Python projects: inventory, evidence,
  policy, OpenMinion agent turns (license-reader and advisor subagents, a
  writer agent with an approval-gated tool), `DEPENDENCIES.md`, receipts and a
  cache.
- Tested end to end with Qwen3.5-2B on llama.cpp (CPU). Receipts from real
  runs are in `receipts/`.
- 74 tests, including end-to-end runs through the real OpenMinion runtime
  against a scripted model server.
- `scripts/repro_findings.py` runs 15 offline checks covering 15 of the 16
  OpenMinion findings (`--only F4` runs one).
- `clearance replay <receipt>` re-prints a recorded run without a model.

## Next steps

- Merge several answers for one package (the small model sometimes returns
  'Apache-2.0' and 'BSD-3-Clause' as two items instead of 'A AND B').
- Add more license fingerprints (Artistic, EPL, CDDL, Zlib, BSL-1.0).
- Read `uv.lock` and `poetry.lock` without an installed environment.
- Add a GitHub Action: `clearance check --no-agent --strict` on PRs that change
  dependencies.
- Try a larger hosted model, and the Cortensor preset once Portal access is
  available.
- Drop shim fixes as OpenMinion fixes F4, F7, F8 and F15 upstream.

## Known issues

- With Qwen3.5-2B, an agent run on the example takes about 5 minutes on CPU,
  and the model is often wrong. Wrong answers end in "review", never in a
  wrong "clear".
- Needs the project's installed environment (or `--online` for PyPI
  metadata).
- On llama.cpp, the compatibility shim is required (findings F7 and F8).
- Not legal advice.
