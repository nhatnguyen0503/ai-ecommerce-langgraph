from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class OrderItem(BaseModel):
    name: str
    qty: int
    price: float


class OrderOut(BaseModel):
    id: str
    customer_name: str
    customer_email: str
    items: list[OrderItem]
    total_amount: float
    currency: str
    status: str
    warehouse: str
    order_date: datetime
    delivered_date: datetime | None

    model_config = {
        "from_attributes": True
    }  # allows Pydantic to read from SQLAlchemy model attributes


class ReturnEligibilityOut(BaseModel):
    eligible: bool
    days_since_delivery: int | None = None
    reason: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    id: int
    email: str
    role: str

    model_config = {"from_attributes": True}


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    thread_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: bool


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool


class ChatOut(BaseModel):
    thread_id: str
    reply: str | None
    waiting_for: Literal["customer_confirmation", "admin_approval"] | None
    question: dict[str, Any] | None


class ReturnRequestOut(BaseModel):
    """What the admin dashboard needs: ids, amount, status. No customer name or email."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: str
    amount_eur: Decimal
    status: str
    created_at: datetime


class DecisionOut(BaseModel):
    request_id: int
    status: str
    customer_reply: str | None


class ThreadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    created_at: datetime


class MessageOut(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class HistoryOut(BaseModel):
    thread_id: str
    messages: list[MessageOut]
    waiting_for: Literal["customer_confirmation", "admin_approval"] | None
    question: dict[str, Any] | None
