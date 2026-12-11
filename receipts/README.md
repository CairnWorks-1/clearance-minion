# Receipts from real runs

Every file here comes from a real `clearance check` run: OpenMinion 0.1.26
driving Qwen3.5-2B (Q4_K_M) on llama.cpp b13171, on a CPU. Nothing is edited.
Each receipt records every agent turn (run, session and thread ids,
OpenMinion's `llm_call_counts_by_purpose`, outcome) and every model call the
shim saw (purpose, tokens, seconds, fixes applied, the first 400 characters of
the reply).

| File | Run | What it shows |
| --- | --- | --- |
| `early/linkcard-run1..3.json` | first runs, before the shim's closure fix | the writer's tool ran, then the turn failed `act_closure_unverified` (F3, F4); run 3: verification and the retry loop |
| `linkcard-run4.json` | first fully working run | prompt_toolkit: MIT rejected, retry on the same thread, BSD-3-Clause verified; dateutil verified (before the completeness check existed); approval-gated write; 12 model calls, 291 s |
| `dogfood/cortensor-entry-20261211T120640Z.json` | Clearance on its own repo, with an earlier build | 46 packages; prompt_toolkit 'OTHER' rejected twice, so it went to review; the same write approved twice (F14); the repeat guard invented a final answer (F16) |
| `dogfood/cortensor-entry-20261211T125741Z.json` | Clearance on its own repo, final build | prompt_toolkit BSD-3-Clause verified on the first try; clear to ship (45 clear, 1 conditions); produced the repo's own `DEPENDENCIES.md` |
| `take1/` | first demo recording (replaced) | the model wrong on all three packages twice, so all three went to review; deny run: `task_update` filled in, tool call discarded, canned clarify (F13) |
| `demo/` | the recorded demo | metadata-only run; agent run: prompt_toolkit MIT rejected, then BSD-3-Clause verified on a retry at 0.8, dateutil rejected as incomplete both ways, write approved; the judge's reply looped until `max_tokens`, so the turn was `act_closure_unverified` after the write (F3); rerun: cache hit, write denied. `model-calls.jsonl` has every model call of both agent runs (numbering restarts at 1 for the second run) |
