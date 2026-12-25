"""Cancelling orders: refund at once before shipping, after the parcel is back otherwise."""

from decimal import Decimal

import pytest

from app.clock import utc_now_naive
from app.models import Order, OrderEvent, Refund
from app.repositories.order_repository import OrderRepository
from app.services.order_service import (
    OrderCannotBeCancelledError,
    OrderNotFoundError,
    OrderService,
)


def add_order(db, owner, order_id: str, status: str, total: float = 59.90) -> None:
    db.add(
        Order(
            id=order_id,
            customer_name="Owner",
            customer_email="owner@test.fi",
            items=[],
            total_amount=total,
            status=status,
            order_date=utc_now_naive(),
            delivered_date=utc_now_naive() if status == "delivered" else None,
            user_id=owner.id,
        )
    )
    db.commit()


def service(db) -> OrderService:
    return OrderService(OrderRepository(db), window_days=14)


def refunds(db) -> int:
    return db.query(Refund).count()


def events(db, order_id: str, event_type: str) -> int:
    return db.query(OrderEvent).filter_by(order_id=order_id, event_type=event_type).count()


# --- customer cancels ---------------------------------------------------------------


def test_processing_order_is_cancelled_and_refunded_at_once(db, owner):
    add_order(db, owner, "FI-40001", "processing", total=59.90)

    status = service(db).cancel_order("FI-40001", owner)

    assert status == "cancelled"
    refund = db.query(Refund).one()
    assert refund.amount_eur == Decimal("59.90")
    assert refund.reason == "cancellation"
    assert events(db, "FI-40001", "cancelled") == 1
    assert events(db, "FI-40001", "refund_issued") == 1


@pytest.mark.parametrize("status", ["in_transit", "ready_for_pickup"])
def test_moving_parcel_is_intercepted_without_refund(db, owner, status):
    add_order(db, owner, "FI-40001", status)

    new_status = service(db).cancel_order("FI-40001", owner)

    assert new_status == "cancellation_requested"
    assert refunds(db) == 0  # money only after the parcel is back
    assert events(db, "FI-40001", "cancellation_requested") == 1


def test_delivered_order_cannot_be_cancelled(db, owner):
    add_order(db, owner, "FI-40001", "delivered")

    with pytest.raises(OrderCannotBeCancelledError):
        service(db).cancel_order("FI-40001", owner)

    assert db.get(Order, "FI-40001").status == "delivered"
    assert refunds(db) == 0


def test_other_customers_order_is_not_found(db, owner, other_customer):
    add_order(db, owner, "FI-40001", "processing")

    with pytest.raises(OrderNotFoundError):
        service(db).cancel_order("FI-40001", other_customer)

    assert db.get(Order, "FI-40001").status == "processing"


def test_cancelling_twice_changes_nothing(db, owner):
    add_order(db, owner, "FI-40001", "processing")
    svc = service(db)

    svc.cancel_order("FI-40001", owner)
    second = svc.cancel_order("FI-40001", owner)

    assert second == "cancelled"
    assert refunds(db) == 1
    assert events(db, "FI-40001", "cancelled") == 1


# --- warehouse confirms the parcel is back --------------------------------------------


def test_returned_parcel_completes_the_cancellation(db, owner, admin_user):
    add_order(db, owner, "FI-40001", "in_transit", total=120.00)
    svc = service(db)
    svc.cancel_order("FI-40001", owner)

    refund = svc.confirm_parcel_returned("FI-40001", admin_user)

    assert db.get(Order, "FI-40001").status == "cancelled"
    assert refund.amount_eur == Decimal("120.00")
    assert refunds(db) == 1


def test_parcel_cannot_be_confirmed_without_a_cancellation(db, owner, admin_user):
    add_order(db, owner, "FI-40001", "processing")

    with pytest.raises(OrderCannotBeCancelledError):
        service(db).confirm_parcel_returned("FI-40001", admin_user)

    assert refunds(db) == 0
