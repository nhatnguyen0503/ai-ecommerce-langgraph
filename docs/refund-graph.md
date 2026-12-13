# Refund graph (LangGraph, human-in-the-loop)

A customer asks for a return in the chat. The graph finds the order, checks that it belongs
to the customer and is still inside the 14-day return window, and then:

- refunds up to **100 EUR** are approved automatically;
- larger refunds **pause the graph** until an admin approves or rejects them. The pause can
  last hours and survives a server restart, because the state is stored in Postgres.

The LLM only reads the customer's intent and writes the final reply. Every business
decision (ownership, return window, approval) is plain Python in `OrderService`.

Code: `backend/app/agent/refund/` (`graph.py`, `nodes.py`, `state.py`, `context.py`,
`llm.py`, `checkpointer.py`).

## Graph

```mermaid
flowchart TD
    START([start]) --> extract_intent
    extract_intent -->|order id found| lookup_order
    extract_intent -->|no order id| respond
    lookup_order -->|own order + wants a return| check_eligibility
    lookup_order -->|not found / status question| respond
    check_eligibility -->|eligible| approval_gate
    check_eligibility -->|not delivered / window passed| respond
    approval_gate -->|"<= 100 EUR"| finalize
    approval_gate -->|"> 100 EUR"| escalate_for_approval
    escalate_for_approval --> wait_for_decision
    wait_for_decision -.->|"pause: interrupt()"| ADMIN[[admin decides]]
    ADMIN -.->|"Command(resume=...)"| wait_for_decision
    wait_for_decision --> finalize
    finalize --> respond
    respond --> END([end])
```

| Node | What it does |
|---|---|
| `extract_intent` | LLM (structured output) reads the chat: which order, and does the customer want a return? |
| `lookup_order` | Loads the order **for this viewer**; another customer's order is treated as not found. |
| `check_eligibility` | 14-day return window, counted from the delivery date. |
| `approval_gate` | Decides only: `auto_approved` (<= ceiling) or `pending`. No side effects. |
| `escalate_for_approval` | Writes a `pending` row to `return_requests` (with the `thread_id`). |
| `wait_for_decision` | Calls `interrupt()` with `{return_request_id, order_id, amount_eur}` and waits. |
| `finalize` | Writes the auto-approved request (small refunds) and an outcome note. |
| `respond` | LLM writes the reply from a short list of safe facts. |

## State vs. context

| | State (`AgentState`) | Context (`GraphContext`) |
|---|---|---|
| Contains | order id, order facts, eligibility, approval status, request id, messages | `OrderService`, the viewer, the LLM, thread id, refund ceiling |
| Saved? | Yes, checkpointed after **every** node | **Never** |
| Passed how | Built up by the nodes | `invoke(..., context=ctx)` on every run **and** every resume |
| Rule | Small, and **no PII** (no name, email or address) | Live objects (DB session, API client) that cannot be serialized |

## Human-in-the-loop flow

```text
Customer request                         Admin request (minutes or hours later)
-----------------                        --------------------------------------
invoke(message)                          decide_return_request(id, admin, approved)
  -> ... -> escalate_for_approval          (atomic UPDATE ... WHERE status = 'pending')
  -> wait_for_decision: interrupt()      invoke(Command(resume={"approved": ...}))
  -> state saved, graph paused             -> wait_for_decision re-runs, interrupt() returns
                                           -> finalize -> respond -> end
```

`thread_id` links the two: it is the key of the checkpoint and it is stored on the
`return_requests` row, so the admin side knows which conversation to resume.

## Design decisions

- **Side effects live in their own node.** On resume, LangGraph re-runs the paused node
  from its first line. If `wait_for_decision` wrote the return request, every resume would
  insert a duplicate. `escalate_for_approval` finishes (and is checkpointed) before the
  pause, so the row is written exactly once.
- **The decision is stored before the graph resumes.** `decide_return_request` uses
  `UPDATE ... WHERE status = 'pending'` and checks the row count, so a request can be decided
  only once, even with two admins clicking at the same time. The graph only reads the result.
- **No ID probing.** Someone else's order looks exactly like an order that does not exist.
- **Minimal data to the LLM.** The reply prompt gets ids, status, amount and dates only;
  a test checks that the customer's name and email never reach it.
- **The amount comes from the database.** The refund amount is the order total, never a
  number the LLM or the customer provides.
- **Durable checkpoints.** `PostgresSaver` when `DATABASE_URL` is Postgres, `SqliteSaver`
  for local development without Docker. `setup()` creates the `checkpoint*` tables, and
  `alembic/env.py` ignores them, so autogenerate never tries to drop them.
- **The LLM is injected.** Nodes depend on the `SupportLLM` protocol, so tests use a fake
  and never call Groq.

## Run it

The demo runs the customer turn and the admin decision as **two separate processes**, to
show that the conversation survives a restart. It needs `GROQ_API_KEY` and seeded data
(seeding runs when the API starts: `uv run uvicorn app.main:app`, then Ctrl+C).

```bash
cd backend

# 1. Customer: 219 EUR, so the graph pauses
uv run python -m scripts.refund_demo start --email liisa@example.fi --thread demo-1 \
    --text "I want to return order FI-10236"

# 2. Admin: approve (or --reject); a new process resumes the graph
uv run python -m scripts.refund_demo resume --thread demo-1 \
    --admin-email admin@example.fi --approve

# 3. Resuming a finished thread is refused
uv run python -m scripts.refund_demo resume --thread demo-1 \
    --admin-email admin@example.fi --approve
```

With Postgres you can see the saved checkpoints:

```bash
docker compose exec db psql -U ecommerce -d ecommerce \
    -c "select thread_id, count(*) from checkpoints group by thread_id;"
```

## Tests

`backend/tests/test_refund_graph.py` runs the real graph with a fake LLM and `InMemorySaver`:

- **One customer turn:** no order id, status question, someone else's order, not yet
  delivered, outside the return window, auto-approved refund, no PII sent to the LLM, and a
  large refund that pauses.
- **Resume:** the interrupt payload holds only ids and the amount; approve and reject both
  finish with one reply and exactly one `return_requests` row.
- **Restart:** a brand-new graph object that shares only the checkpointer can resume the
  thread.

`backend/tests/test_return_requests.py` covers the database side (amount, ownership,
deciding only once), and `backend/tests/test_checkpointer.py` the database URL conversion.

## Not done yet

- HTTP endpoints for the chat and the admin decision (with auth: the thread must belong to
  the customer, and `decided_by` comes from the admin's JWT).
- Cancelling orders, and a Posti return shipment after an approved return.
- A connection pool for the checkpointer in the API (the scripts use one connection).
