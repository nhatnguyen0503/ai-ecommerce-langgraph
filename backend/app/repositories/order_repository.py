from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.models import Order, OrderEvent, Refund, ReturnRequest


class OrderRepository:
    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, order_id: str) -> Order | None:
        """Get order by id"""
        stmt = select(Order).where(Order.id == order_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def list_all(self) -> Sequence[Order]:
        """List all orders"""
        stmt = select(Order)
        return self.session.execute(stmt).scalars().all()

    def add_event(self, event: OrderEvent) -> None:
        self.session.add(event)

    def commit(self) -> None:
        self.session.commit()

    def add_return_request(self, request: ReturnRequest) -> None:
        self.session.add(request)

    def get_return_request(self, request_id: int) -> ReturnRequest | None:
        return self.session.get(ReturnRequest, request_id)

    def decide_if_pending(
        self, request_id: int, status: str, admin_id: int, decided_at: datetime
    ) -> bool:
        """One atomic UPDATE: only a row that is still 'pending' changes."""
        stmt = (
            update(ReturnRequest)
            .where(ReturnRequest.id == request_id, ReturnRequest.status == "pending")
            .values(status=status, decided_by_user_id=admin_id, decided_at=decided_at)
        )
        result = cast(CursorResult[Any], self.session.execute(stmt))
        return result.rowcount == 1

    def add_refund(self, refund: Refund) -> None:
        self.session.add(refund)

    def get_refund_for_order(self, order_id: str) -> Refund | None:
        """The refund already issued for this order, if any (an order is refunded at most once)."""
        stmt = select(Refund).where(Refund.order_id == order_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def list_return_requests(self, status: str) -> Sequence[ReturnRequest]:
        stmt = (
            select(ReturnRequest)
            .where(ReturnRequest.status == status)
            .order_by(ReturnRequest.created_at)
        )
        return self.session.execute(stmt).scalars().all()
