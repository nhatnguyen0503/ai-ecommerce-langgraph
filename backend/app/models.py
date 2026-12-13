from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Numeric, String, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Order(Base):
    __tablename__ = "orders"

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

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    reason: Mapped[str]
    amount_eur: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    # pending | approved | rejected | auto_approved
    status: Mapped[str] = mapped_column(server_default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    # NEW: which conversation to resume, and who decided
    thread_id: Mapped[str | None] = mapped_column(index=True)
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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
        CheckConstraint("event_type IN ('address_changed')", name="ck_order_events_event_type"),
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
