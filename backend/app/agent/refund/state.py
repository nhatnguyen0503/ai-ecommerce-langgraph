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
