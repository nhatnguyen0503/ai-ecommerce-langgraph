"""Warehouse receives a returned parcel: refund once, close the return and the order."""

from decimal import Decimal

import pytest

from app.clock import utc_now_naive
from app.models import Order, OrderEvent, Refund, ReturnRequest
from app.repositories.order_repository import OrderRepository
from app.services.order_service import OrderService, ReturnNotAwaitedError


def add_return(db, owner, status: str, total: float = 89.00) -> int:
    db.add(
        Order(
            id="FI-60001",
            customer_name="Owner",
            customer_email="owner@test.fi",
            items=[],
            total_amount=total,
            status="delivered",
            order_date=utc_now_naive(),
            delivered_date=utc_now_naive(),
            user_id=owner.id,
        )
    )
    request = ReturnRequest(order_id="FI-60001", reason="test", amount_eur=total, status=status)
    db.add(request)
    db.commit()
    return request.id


def service(db) -> OrderService:
    return OrderService(OrderRepository(db), window_days=14)


def test_received_parcel_refunds_and_closes_the_return(db, owner, admin_user):
    request_id = add_return(db, owner, "awaiting_return", total=89.00)

    refund = service(db).receive_returned_parcel(request_id, admin_user)

    assert refund.amount_eur == Decimal("89.00")
    assert refund.reason == "return"
    assert db.get(ReturnRequest, request_id).status == "refunded"
    assert db.get(Order, "FI-60001").status == "returned"
    assert db.query(OrderEvent).filter_by(event_type="return_received").count() == 1


def test_receiving_the_same_parcel_twice_pays_once(db, owner, admin_user):
    request_id = add_return(db, owner, "awaiting_return")
    svc = service(db)

    first = svc.receive_returned_parcel(request_id, admin_user)
    second = svc.receive_returned_parcel(request_id, admin_user)

    assert first.id == second.id
    assert db.query(Refund).count() == 1
    assert db.query(OrderEvent).filter_by(event_type="return_received").count() == 1


@pytest.mark.parametrize("status", ["pending", "approved", "auto_approved", "rejected"])
def test_return_without_a_label_cannot_be_received(db, owner, admin_user, status):
    request_id = add_return(db, owner, status)

    with pytest.raises(ReturnNotAwaitedError):
        service(db).receive_returned_parcel(request_id, admin_user)

    assert db.query(Refund).count() == 0
    assert db.get(Order, "FI-60001").status == "delivered"
