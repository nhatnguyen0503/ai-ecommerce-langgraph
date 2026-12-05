# Agent from scratch (no framework)

Before moving the support agent to LangGraph, I wrote a minimal version by hand in
`backend/app/agent/`, without LangChain or LangGraph. The goal was to understand what an
agent framework does under the hood.

## What I built

- **Three tools** (`tools.py`): `get_order`, `check_return_eligibility` and `check_stock`.
  Each tool is a plain Python function with a JSON schema that tells the LLM what it does
  and when to use it.
- **The agent loop** (`loop.py`): call the LLM with the conversation and the tool schemas,
  run the tools it asks for, send the results back, and repeat until the model answers in
  plain text (at most 5 rounds).
- **Error handling**: `run_tool` never raises. Unknown tools, broken JSON, wrong arguments
  and crashes inside a tool all become `{"error": ...}`, so the model can correct itself.
- **Multi-turn chat** (`scripts/chat.py`): the conversation is kept between questions, so
  the customer can say "Can I return it?" after asking about an order.
- **Tests**: 48 tests, including the whole loop with a scripted fake LLM (no network,
  no tokens, runs in CI).

## How it maps to LangGraph

| My code                                  | LangGraph                                      |
| ---------------------------------------- | ---------------------------------------------- |
| `messages` list                          | graph state (`MessagesState`)                  |
| one LLM call in `run_agent`              | the "agent" node                               |
| `run_tool` + `TOOLS` lookup              | `ToolNode`                                     |
| `if not message.tool_calls: return`      | conditional edge (`tools_condition`)           |
| `MAX_ITERATIONS`                         | `recursion_limit`                              |
| list kept in memory by `scripts/chat.py` | checkpointer + `thread_id` (persistent memory) |

## What LangGraph adds

- **Persistence**: with a checkpointer the conversation survives a backend restart. My
  version loses it when the script stops.
- **Human in the loop**: `interrupt()` can pause the graph until an admin approves a refund
  over 100 EUR, then resume it. My loop can only run from start to finish.
- **Streaming**: tokens and node names can be sent to the UI while the agent is working.
- **Explicit graphs**: branches, retries and several agents are easier to build, read and
  draw than nested `if` statements.
- **Tracing integration**: every step can be sent to LangSmith without custom logging.

## Production-style tools (item 15)

- **One source of truth for arguments**: each tool has a Pydantic model (`OrderIdArgs`,
  `StockArgs`, `AddressArgs`). The same model validates the LLM's arguments and generates the
  JSON schema the LLM sees, so rules like "postal code is 5 digits" are written once.
- **A write tool**: `change_delivery_address` changes where an order is delivered. The rule
  (only before the parcel reaches the Posti pickup point) lives in `OrderService`, not in the
  tool or the prompt. The new address and an `order_events` audit row are saved in one
  transaction, and repeating the same change does nothing (idempotent).
- **Human confirmation**: when the model calls a write tool, the loop pauses and returns a
  `PendingAction`. Our code shows a summary built from the validated arguments and asks the
  customer yes/no; `resume_agent` then runs the tool (or reports that the customer declined)
  and continues. This is the hand-written version of LangGraph's `interrupt()` and
  `Command(resume=...)`.

## What I learned

- The LLM does not remember anything. The "memory" is the `messages` list that I send
  again on every call, so long conversations cost more tokens.
- The LLM only chooses the tool. Access control and business rules (who owns the order,
  the 14-day window) must live in code, because a prompt can be ignored or manipulated.
- LLM output is untrusted input. The tool runner must validate it, never crash, and return
  clear errors so the model can fix its own mistakes.
- One customer question can mean several LLM calls (ask for a tool, then read the result).
  This is why agents are slower and more expensive than a single chatbot reply.
- A scripted fake LLM makes agent tests fast, free and deterministic.
- Write tools need more safety than read tools: a business rule in code, an audit row, and
  a confirmation that the customer gives to our code, not to the LLM. When I told the agent
  "I already confirmed", the model believed me, but the code still asked.
