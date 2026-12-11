# What We Learned

Building a useful agent on OpenMinion 0.1.26 with a free 2B model on a CPU
taught us more about agent design than a large hosted model would have. Every
weakness shows up, and every extra model call costs about 20 seconds.

## 1. Spend the model only where judgment is needed

The first design gave the license reader a `read_license` tool and let it
explore. Each turn took 6–10 model calls and up to 7.5 minutes, then often
failed in the closure judge.

The design that works:
1. Settle everything metadata can settle in plain Python. That is 13 of 16
   packages on the example and 45 of 46 on Clearance itself.
2. Batch what is left into one turn with the evidence inline.
3. Keep exactly one tool: the one with a side effect.

Turns went from minutes to about a minute, and from 6–10 calls to 2.

**Lesson:** in OpenMinion a tool turn costs a multiple of a plain turn (F1).
Put a tool where you need a gate or a side effect, not where a function
argument would do.

## 2. Never accept a model answer you can check

Qwen3.5-2B regularly makes three kinds of mistake:
- it names classifier strings ("BSD License") instead of SPDX ids;
- it calls a BSD-3 text "MIT";
- it paraphrases when asked to quote.

Clearance accepts an answer only when both checks pass:
- the quote's words appear in the shipped license text;
- the text matches the named license's fingerprint, every license in the text
  is accounted for, and anything it cannot fingerprint goes to a human.

A rejected answer gets one retry on the same thread with the reason, and
OpenMinion's `thread_id` makes that a one-line change.

The retry also has to be a *different sample*. At temperature 0.2 the 2B model
gave the same wrong answer twice, even with feedback. Replaying the real
request, a retry at 0.8 named BSD-3-Clause for prompt_toolkit in 2 of 5 tries.
Clearance now samples the retry at 0.8, and in the recorded demo the model
went from MIT (rejected: an MIT text contains "permission is hereby granted,
free of charge" and this one does not) to BSD-3-Clause, which verified. When the model stays wrong, the package ends in
**review** with the rejected answer as evidence. It never ends in a wrong
**clear**.

Building the checker found bugs in the checker too:
- Verification first saw only the first 1,600 characters, so python-dateutil's
  BSD section (at character 1,851) was invisible, and an `Apache-2.0` answer
  passed although the file is `Apache-2.0 AND BSD-3-Clause`.
- The GPL fingerprint forbade the word "lesser", but the real GPL-2.0 preamble
  mentions the Lesser GPL.

Both were fixed with tests. We found them by running the checker over every
license file installed in both virtualenvs.

## 3. "Completed" does not mean "succeeded"

`Agent.run` returned `run_state="completed"` with the text "closure judgment
unavailable" (F3), and `forced_tools` let a model skip the forced tool and
still complete (F2). The application has to check outcomes itself:
- `metadata["brain_status"]` after every turn;
- the tool's own side-effect flag (`written`), never the model's claim that it
  wrote the file.

Clearance's receipts record both.

We also tested what did *not* help, by replaying the real request against
the model:
- removing OpenMinion's 9k-character prefix: the same wrong answer;
- one package per prompt: the same;
- Qwen3.5's thinking mode: 2,048 tokens without an answer.

The limit was the model, not the framing. That is exactly why verification is
the design, not an add-on.

## 4. Measure the calls, not just the turns

The SDK reports `llm_call_counts_by_purpose`, which helped, but the full
picture only appeared once every request went through a logging shim:
- the freshness classifier on every turn;
- the judge;
- final-answer repairs;
- the repeat guard's forced answer.

The per-call receipts are how we found F1, F14, F15 and F16. Anyone building
on OpenMinion should log at the HTTP layer at least once.

## 5. Small models punish prompt bloat and hidden instructions

On tool turns OpenMinion sends a long prefix:
- 38 runtime tool names the agent cannot call (F12);
- host paths (F12);
- a `task_update` object added to every tool schema (F13);
- an instruction never to reveal license information, given to a license
  agent (F5).

A 2B model visibly follows the loudest instruction: early runs echoed
`task_update:` headers instead of JSON. Putting the output contract at the end
of the user message helped, and so did keeping turns tool-free.

## 6. Local models need a compatibility layer, and that is product feedback

Four mismatches between OpenMinion and llama.cpp each broke turns outright:
- more than one system message (F7);
- named `tool_choice` (F8);
- an uncapped `max_tokens` (F9);
- a configured temperature that is never sent (F15).

A 200-line in-process shim fixes all four and logs what it changed. Every fix
belongs in OpenMinion's provider profiles, which already exist for the
Cortensor Portal and MiniMax.

## 7. Human approval needs memory

OpenMinion's approval gate is the right primitive. It paused every write and
honoured every denial. But in one real run the turn resumed after the judge
said "close", and the same write was put to the operator twice (F14). For a
non-idempotent tool that is a real hazard. Clearance now approves one write
per run and denies repeats without asking. The SDK should remember approvals
per tool call.

## 8. Honest limits

- On CPU an agent run on the example takes about 5 minutes; a larger hosted
  model would be far faster. The code is model-agnostic, but only Qwen3.5-2B
  on llama.cpp was tested end to end.
- Fingerprints cover about 15 licenses. Everything else is a human decision,
  by design.
- Clearance is an engineering aid. It reports evidence and suggested actions,
  not legal conclusions.
