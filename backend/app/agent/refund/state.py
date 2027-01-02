"""Graph state. Saved by the checkpointer after every node, so keep it small,
JSON-friendly and free of personal data (no names, no emails)."""

from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from app.agent.refund.context import IntentKind


class OrderFacts(TypedDict):
    """The only order fields the graph (and the LLM) may see."""

    id: str
    status: str
    total_amount: float
    delivered_date: str | None


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    order_id: str | None
    intent_kind: IntentKind
    order: OrderFacts
    eligibility: dict[str, Any] | None
    approval_status: str | None
    return_request_id: int | None
    outcome_note: str | None
    cancel_confirmed: bool | None
    cancel_result: str | None
    return_tracking_code: str | None
    memory_update: str | None


# Results of ONE turn. extract_intent clears them at the start of every new customer
# message, so the next turn never sees the last turn's outcome. Not listed on purpose:
# messages (the history) and order_id (so "can I return it?" still means the same order).
PER_TURN_FIELDS = (
    "order",
    "eligibility",
    "approval_status",
    "return_request_id",
    "outcome_note",
    "cancel_confirmed",
    "cancel_result",
    "return_tracking_code",
    "memory_update",
)
