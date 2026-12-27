from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Numeric, String, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

ORDER_STATUSES = (
    "processing",
    "in_transit",
    "ready_for_pickup",
    "delivered",
    "cancellation_requested",
    "cancelled",
    "returned",
)

ORDER_EVENT_TYPES = (
    "address_changed",
    "cancelled",
    "cancellation_requested",
    "intercept_failed",
    "return_label_created",
    "return_received",
    "refund_issued",
)

RETURN_REQUEST_STATUSES = (
    "pending",
    "approved",
    "rejected",
    "auto_approved",
    "awaiting_return",
    "refunded",
)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (CheckConstraint(f"status IN {ORDER_STATUSES}", name="ck_orders_status"),)

    id: Mapped[str] = mapped_column(primary_key=True)
    customer_name: Mapped[str]
    customer_email: Mapped[str] = mapped_column(index=True)
    items: Mapped[list[dict]] = mapped_column(JSON)  # [{"name": ..., "qty": ..., "price": ...}]
    total_amount: Mapped[float]
    currency: Mapped[str | None] = mapped_column(default="EUR")
    status: Mapped[str]  # processing | in_transit | ready_for_pickup | delivered
    warehouse: Mapped[str | None] = mapped_column(default="Posti Helsinki Hub")
    order_date: Mapped[datetime]
    delivered_date: Mapped[datetime | None]

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)

    # Delivery address. Nullable: orders created before this column have none.
    shipping_street: Mapped[str | None]
    shipping_postal_code: Mapped[str | None] = mapped_column(String(5))  # Finnish: 5 digits
    shipping_city: Mapped[str | None]


class ReturnRequest(Base):
    __tablename__ = "return_requests"
    __table_args__ = (
        CheckConstraint(f"status IN {RETURN_REQUEST_STATUSES}", name="ck_return_requests_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    reason: Mapped[str]
    amount_eur: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    # see RETURN_REQUEST_STATUSES; awaiting_return = label created, refunded = parcel received.
    status: Mapped[str] = mapped_column(server_default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    # NEW: which conversation to resume, and who decided
    thread_id: Mapped[str | None] = mapped_column(index=True)
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    return_tracking_code: Mapped[str | None]


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('admin', 'customer')", name="ck_users_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(unique=True, index=True)
    hashed_password: Mapped[str]
    role: Mapped[str] = mapped_column(server_default="customer")
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.CURRENT_TIMESTAMP(),
    )


class OrderEvent(Base):
    """Audit trail: one row for every change made to an order."""

    __tablename__ = "order_events"
    __table_args__ = (
        CheckConstraint(f"event_type IN {ORDER_EVENT_TYPES}", name="ck_order_events_event_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    event_type: Mapped[str]
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    details: Mapped[dict] = mapped_column(JSON)  # e.g. {"old": {...}, "new": {...}}
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.CURRENT_TIMESTAMP(),
    )


class Refund(Base):
    """One refund per order, at most. The unique order_id makes refunding twice impossible."""

    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint("reason IN ('cancellation', 'return')", name="ck_refunds_reason"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), unique=True)
    amount_eur: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    reason: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.CURRENT_TIMESTAMP(),
    )


class ChatThread(Base):
    """A conversation with the support graph. Its id is the LangGraph thread_id.

    The server creates the id, and only the owner may use it: a customer who guesses
    another thread id gets 404, never someone else's conversation.
    """

    __tablename__ = "chat_threads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # uuid4 as text
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.CURRENT_TIMESTAMP(),
    )
