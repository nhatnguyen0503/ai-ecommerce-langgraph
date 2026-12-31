# Support graph (LangGraph, human-in-the-loop)

The customer writes in the chat. The graph first works out **what they want** (order status,
return, cancel, product question, or something unclear), finds the order if one is needed,
checks that it belongs to the customer, and then:

- **Return:** inside the 14-day window, refunds up to **100 EUR** are approved
  automatically; larger ones **pause the graph** until an admin decides. An approved return
  gets a Posti return code; the money is paid when the parcel reaches the warehouse.
- **Cancel:** the graph **asks the customer to confirm** before changing anything. Before
  shipping, the order is cancelled and refunded at once; once the parcel is moving, Posti is
  asked to stop it and the refund waits until it is back.

Both pauses can last hours and survive a server restart, because the state is stored in
Postgres. The LLM only reads the customer's intent and writes the final reply. Every business
decision is plain Python in `OrderService`; the full lifecycle is in
[order-lifecycle.md](order-lifecycle.md).

Code: `backend/app/agent/refund/` (`graph.py`, `nodes.py`, `state.py`, `context.py`,
`llm.py`, `checkpointer.py`).

## Graph

```mermaid
flowchart TD
    START([start]) --> extract_intent
    extract_intent -->|product question / unclear / no order id| respond
    extract_intent -->|order id found| lookup_order
    lookup_order -->|return| check_eligibility
    lookup_order -->|cancel + not delivered yet| confirm_cancel
    lookup_order -->|not found / status / cannot cancel| respond
    check_eligibility -->|eligible| approval_gate
    check_eligibility -->|not delivered / window passed| respond
    approval_gate -->|"<= 100 EUR"| finalize
    approval_gate -->|"> 100 EUR"| escalate_for_approval
    escalate_for_approval --> acknowledge
    acknowledge --> wait_for_decision
    wait_for_decision -.->|"pause: interrupt()"| ADMIN[[admin decides]]
    ADMIN -.->|"Command(resume=...)"| wait_for_decision
    wait_for_decision --> finalize
    confirm_cancel -.->|"pause: interrupt()"| CUSTOMER[[customer confirms]]
    CUSTOMER -.->|"Command(resume=...)"| confirm_cancel
    confirm_cancel --> apply_cancellation
    apply_cancellation --> respond
    finalize --> respond
    respond --> END([end])
```

| Node                    | What it does                                                                                       |
|-------------------------|----------------------------------------------------------------------------------------------------|
| `extract_intent`        | LLM (structured output) reads the chat: which order, and which of 5 intents. Unsure means `other`. |
| `lookup_order`          | Loads the order **for this viewer**; another customer's order is treated as not found.             |
| `check_eligibility`     | 14-day return window, counted from the delivery date.                                              |
| `approval_gate`         | Decides only: `auto_approved` (<= ceiling) or `pending`. No side effects.                          |
| `escalate_for_approval` | Writes a `pending` row to `return_requests` (with the `thread_id`).                                |
| `acknowledge`           | Same function as `respond`: tells the customer the return waits for a review, before the pause.    |
| `wait_for_decision`     | `interrupt({type: "admin_approval", return_request_id, order_id, amount_eur})`.                    |
| `finalize`              | Writes the auto-approved request, then creates the Posti return label for any approved return.     |
| `confirm_cancel`        | `interrupt({type: "customer_confirmation", action, order_id, status})`. No side effects.           |
| `apply_cancellation`    | If the customer said yes, calls `cancel_order()`; the order may have moved on, which is handled.   |
| `respond`               | LLM writes the reply from a short list of safe facts.                                              |

The interrupt payload carries a `type`, so the caller knows **who** must answer: an admin or
the customer.

## State vs. context

|            | State (`AgentState`)                                                      | Context (`GraphContext`)                                        |
|------------|---------------------------------------------------------------------------|-----------------------------------------------------------------|
| Contains   | order id, order facts, eligibility, approval status, request id, messages | `OrderService`, the viewer, the LLM, thread id, refund ceiling  |
| Saved?     | Yes, checkpointed after **every** node                                    | **Never**                                                       |
| Passed how | Built up by the nodes                                                     | `invoke(..., context=ctx)` on every run **and** every resume    |
| Rule       | Small, and **no PII** (no name, email or address)                         | Live objects (DB session, API client) that cannot be serialized |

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
- **Ask only when the answer matters.** A delivered or already cancelled order is not
  "confirmed" first and refused afterwards: the graph explains it straight away.
- **Idempotent side effects.** Cancelling, creating the return label and refunding can each
  run twice (a retry, a double click, a re-run node) and still happen once.

## HTTP API

The graph is created once when the API starts (`lifespan`): one checkpointer connection and
one LLM client, shared by every request through the `get_agent_runtime` dependency.

| Method | Path                           | Who      | What                                                                 |
|--------|--------------------------------|----------|----------------------------------------------------------------------|
| `POST` | `/chat`                        | customer | Send a message. Without `thread_id`, the server starts a new thread. |
| `POST` | `/chat/stream`                 | customer | Same as `/chat`, streamed as server-sent events.                     |
| `POST` | `/chat/{thread_id}/confirm`    | customer | Answer yes/no to the cancel question.                                |
| `GET`  | `/admin/returns`               | admin    | Return requests waiting for a decision.                              |
| `POST` | `/admin/returns/{id}/decision` | admin    | Approve or reject, then resume the customer's conversation.          |

Every chat call returns `reply` (the agent's new message, if any) and `waiting_for`:
`customer_confirmation` (show yes/no buttons, the `question` has the order) or
`admin_approval` (the return is under review).

Security rules:

- **A thread belongs to one customer.** The server creates thread ids (UUIDs) in
  `chat_threads`; another customer's thread answers 404, exactly like a missing one.
- **The admin comes from the JWT**, never from the request body; unknown fields are rejected
  (422), and non-admins get 403.
- **Decisions are stored first**, atomically and once (a second decision is 409), then the
  graph resumes with the **order owner** as the viewer.
- Messages are limited to 2000 characters.

`ChatService` holds the logic; the routers only map requests and errors to HTTP.
Tests: `tests/test_chat_api.py` (real graph, `InMemorySaver`, scripted LLM).

### Streaming (`POST /chat/stream`)

Same input and the same final result as `POST /chat`, sent as server-sent events while the
graph runs:

| Event    | When                                     | Data                                                         |
|----------|------------------------------------------|--------------------------------------------------------------|
| `thread` | first                                    | `{"thread_id": ...}`                                         |
| `status` | a node starts                            | `{"node": "lookup_order"}`; the browser shows a friendly label |
| `token`  | the LLM writes part of the reply         | `{"text": "Your order "}`                                    |
| `done`   | the turn is over                         | the same body as `POST /chat`                                |
| `error`  | the graph failed after the stream began  | `{"detail": ...}` (no internals)                             |

`graph.stream(stream_mode=["tasks", "messages"])` gives both: `tasks` reports when a node starts,
`messages` carries the LLM tokens. Only chunks (`AIMessageChunk`) from the reply nodes
(`respond`, `acknowledge`) are sent, so the JSON from `extract_intent` never reaches the browser,
and the complete `AIMessage` that LangGraph also emits is skipped (otherwise the reply arrives twice).

- The ownership check runs before the response starts, so another customer's thread is still a
  404, not a 200 with an error event.
- `X-Accel-Buffering: no` tells nginx to pass each event through at once.
- The browser reads the stream with `fetch` and `ReadableStream`
  (`frontend/src/services/chatStream.ts`): `EventSource` cannot send a POST or an
  `Authorization` header. Events can be split across network chunks, so the reader buffers
  until a blank line.
- The database session stays open until the stream ends: with the FastAPI version used here,
  `yield` dependencies close after the response is sent.

## Run it

Each command is a **separate process**, to show that a paused conversation survives a
restart. It needs `GROQ_API_KEY` and freshly seeded data (seeding runs when the API starts:
`uv run uvicorn app.main:app`, then Ctrl+C; seeded dates are relative to that moment).

```bash
cd backend

# A. Cancel before shipping: the customer confirms, the order is refunded at once
uv run python -m scripts.refund_demo start --email aino@example.fi --thread c-1 \
    --text "Please cancel order FI-10239"
uv run python -m scripts.refund_demo confirm --thread c-1 --yes

# B. Cancel while in transit: Posti stops the parcel, the warehouse confirms it is back
uv run python -m scripts.refund_demo start --email juha@example.fi --thread c-2 \
    --text "Cancel FI-10237"
uv run python -m scripts.refund_demo confirm --thread c-2 --yes
uv run python -m scripts.warehouse parcel-back --order FI-10237 --staff-email admin@example.fi

# C. Large return: the admin approves, the customer gets a Posti code, the warehouse
#    receives the parcel and the refund is paid
uv run python -m scripts.refund_demo start --email liisa@example.fi --thread r-1 \
    --text "I want to return order FI-10236"
uv run python -m scripts.refund_demo resume --thread r-1 \
    --admin-email admin@example.fi --approve
uv run python -m scripts.warehouse return-received --request 1 --staff-email admin@example.fi
```

`resume` answers an admin question and `confirm` a customer question; each refuses a thread
that waits for the other. Resuming a finished thread is refused too.

With Postgres you can see the saved checkpoints:

```bash
docker compose exec db psql -U ecommerce -d ecommerce \
    -c "select thread_id, count(*) from checkpoints group by thread_id;"
```

## Tests

`backend/tests/test_refund_graph.py` runs the real graph with a fake LLM and `InMemorySaver`:

- **One customer turn:** no order id, status question, someone else's order, not yet
  delivered, outside the return window, auto-approved refund with a Posti code, no PII sent
  to the LLM, and a large refund that pauses.
- **Resume:** the interrupt payload holds only ids and the amount; approve gets a Posti code,
  reject does not; both finish with one reply and exactly one `return_requests` row.
- **Restart:** a brand-new graph object that shares only the checkpointer can resume the
  thread.
- **Routing by intent:** product questions and unclear messages never look up an order; only
  a return request can create a return.
- **Cancelling in chat:** the graph pauses for confirmation; yes before shipping refunds at
  once, yes in transit waits for the parcel, no changes nothing; delivered or already
  cancelled orders are not asked.

The service is tested on its own too: `test_cancel_order.py` (cancel rules, refund once),
`test_return_label.py` (label only when approved, Posti called once, same key same label),
`test_return_received.py` (refund on arrival, once), `test_return_requests.py` (deciding once)
and `test_checkpointer.py` (database URL conversion).

### Checkpointer connections

The API keeps a small psycopg `ConnectionPool` (1–4 connections) for the checkpointer, and
checks each connection before use (`check=ConnectionPool.check_connection`). Neon's free tier
suspends the database after ~5 minutes without queries and closes every open connection; with a
single long-lived connection the next chat failed with "the connection is closed".

## Not done yet

Found during the review of the live demo and planned for later roadmap items:

- **The customer's chat does not update by itself after an admin decides**, and chat history
  is lost on a page reload: chat history and memory (roadmap #20).
- **Per-turn fields** (eligibility, cancel result, ...) stay in the state for the next message
  in the same thread; they should be reset at the start of each turn (roadmap #20).
- **One database user for everything**: the app runs migrations and `PostgresSaver.setup()` at
  startup, so it needs to create tables. A separate migration user and a runtime user with
  fewer rights belong to the guardrails work (roadmap #25).
- **Retries and fallbacks** for LLM errors and rate limits (roadmap #24). A failed graph run
  can leave an empty chat thread; `app.reset_demo` cleans those up for the demo.
- **Proxy buffering** is off for all of `/api/` in nginx; only the chat stream needs it off
  (roadmap #26, small optimisation).
- **`orders.total_amount` is a float**: amounts are formatted with 2 decimals for the LLM, but
  the column should become `Numeric` (separate migration).
- HTTP endpoints for the warehouse actions (they are still a script).
- Real Posti and payment provider APIs (both are mocked).
