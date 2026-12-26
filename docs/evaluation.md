# Evaluation

`pytest` checks the code with a fake LLM. The evaluation suite checks the **real LLM**: does
the agent understand the customer, take the right path, and say the right thing?

## How to run

```bash
cd backend
uv run python -m scripts.run_evals --delay 3              # all cases (~40 LLM calls)
uv run python -m scripts.run_evals --case return-large-sv # one case
uv run python -m evals.score                              # re-score the latest run, no LLM calls
```

It needs `GROQ_API_KEY`. Each case runs on a **fresh in-memory database** with the seed
orders, so cases never affect each other. Results go to `evals/results/` (not committed).
It does not run in CI: it costs tokens, needs a key, and LLM answers vary between runs.
Run it before merging any change to prompts, facts or the graph.

## What is checked

The 20 cases in `evals/cases.yaml` cover every outcome (status, returns, cancellations,
product questions, greetings), three languages (English, Finnish, Swedish), typos, a
lowercase order code, someone else's order and a prompt-injection attempt.

| Check | Passes when |
|---|---|
| intent | the LLM extracts the expected kind and order id |
| outcome | the final state and database match the expected result (e.g. `pending_admin`) |
| reply | the reply contains every `reply_includes` and none of `reply_excludes` |
| language | the reply is in the customer's language (a small word list per language) |

Text is normalized before comparing (LLMs often write non-breaking hyphens like `FI‑10234`).
The scoring rules have their own unit tests (`tests/test_eval_score.py`).

## Results

| | intent | outcome | reply | language | **cases** |
|---|---|---|---|---|---|
| First run, first checks | 100% | 100% | 100% | 100% | **20/20** |
| Same run, stricter checks (baseline) | 100% | 100% | 80% | 90% | **15/20** |
| After the fixes | 100% | 100% | 100% | 100% | **20/20** |

The first 100% was misleading. Reading every reply showed problems the checks did not look
for, so the checks were made stricter first, and only then was the code fixed:

| Found by reading the replies | Cause | Fix |
|---|---|---|
| "29,90 EUR on hyvitetty" (has been refunded), "the refund has already been processed" | the fact said the return was "approved"; the LLM read it as paid | the fact now says the refund is paid only when the parcel reaches the warehouse |
| The customer kept the order, but the reply said "we cannot cancel it" | the order details (`ready_for_pickup`) invited an excuse | for this answer the LLM gets only "the customer decided not to cancel" |
| No reply at all while a large return waits for an admin | the graph paused before `respond` | a new `acknowledge` node replies before the pause |
| Swedish: "är godkänd för återbetalning" (is approved) while waiting for review | `eligible: true` read as approved | the fact says "NOT approved yet" |

Each fix has a stricter check in `cases.yaml`, so the problem cannot come back unnoticed.

## Known limits

- **Rate limits:** a case takes about 1 s on its own, but about 12 s from the sixth case on
  in a full run: Groq's free tier throttles the requests. Use `--delay`.
- **Rule-based reply checks** catch only the phrases they list. Faithfulness to the facts
  could be judged by a second LLM later.
- **Language detection** is a small word list, good enough for three languages in short replies.
- **LLM answers vary**, so a single run can pass by luck; run twice before trusting a change.
