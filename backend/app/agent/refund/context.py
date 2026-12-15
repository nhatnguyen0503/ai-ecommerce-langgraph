"""Per-run dependencies, passed with context=... on every invoke or resume (never checkpointed)."""

from dataclasses import dataclass
from typing import Literal, Protocol

from langchain_core.messages import AnyMessage
from pydantic import BaseModel, Field

from app.models import User
from app.services.order_service import OrderService

IntentKind = Literal["order_status", "return", "cancel", "product_question", "other"]


class Intent(BaseModel):
    order_id: str | None = Field(
        default=None, description="Order code from the customer, e.g. FI-10234. Null if none."
    )
    kind: IntentKind = Field(
        default="other",
        description="What the customer wants: order_status (where is my order), "
        "return (send back / refund), cancel (cancel before it arrives), "
        "product_question (about products), other (greeting or unclear).",
    )


class SupportLLM(Protocol):
    """What the graph needs from an LLM. Real: Groq. Tests: a fake."""

    def extract_intent(self, messages: list[AnyMessage]) -> Intent: ...

    def write_reply(self, messages: list[AnyMessage], facts: str) -> str: ...


@dataclass(frozen=True)
class GraphContext:
    service: OrderService
    viewer: User  # the logged-in customer (from the JWT), never from the LLM
    llm: SupportLLM
    thread_id: str
    refund_ceiling_eur: float
