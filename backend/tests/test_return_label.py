"""Posti return label: only for approved returns, and created exactly once."""

import pytest

from app.clock import utc_now_naive
from app.integrations.posti import FakePostiClient
from app.models import Order, OrderEvent, ReturnRequest
from app.repositories.order_repository import OrderRepository
from app.services.order_service import OrderService, ReturnLabelNotAllowedError


def add_return(db, owner, status: str) -> int:
    db.add(
        Order(
            id="FI-50001",
            customer_name="Owner",
            customer_email="owner@test.fi",
            items=[],
            total_amount=49.90,
            status="delivered",
            order_date=utc_now_naive(),
            delivered_date=utc_now_naive(),
            user_id=owner.id,
        )
    )
    request = ReturnRequest(order_id="FI-50001", reason="test", amount_eur=49.90, status=status)
    db.add(request)
    db.commit()
    return request.id


def label_events(db) -> int:
    return db.query(OrderEvent).filter_by(event_type="return_label_created").count()


def test_approved_return_gets_one_label(db, owner):
    request_id = add_return(db, owner, "auto_approved")
    posti = FakePostiClient()

    code = OrderService(OrderRepository(db), 14, posti=posti).create_return_label(request_id)

    request = db.get(ReturnRequest, request_id)
    assert request.return_tracking_code == code
    assert request.status == "awaiting_return"
    assert label_events(db) == 1


def test_creating_the_label_twice_calls_posti_once(db, owner):
    request_id = add_return(db, owner, "approved")
    posti = FakePostiClient()
    service = OrderService(OrderRepository(db), 14, posti=posti)

    first = service.create_return_label(request_id)
    second = service.create_return_label(request_id)

    assert first == second
    assert posti.calls == 1  # layer 1: the saved code is reused
    assert label_events(db) == 1


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_unapproved_return_gets_no_label(db, owner, status):
    request_id = add_return(db, owner, status)
    posti = FakePostiClient()

    with pytest.raises(ReturnLabelNotAllowedError):
        OrderService(OrderRepository(db), 14, posti=posti).create_return_label(request_id)

    assert posti.calls == 0
    assert db.get(ReturnRequest, request_id).return_tracking_code is None


def test_posti_retry_with_the_same_key_returns_the_same_label():
    posti = FakePostiClient()

    first = posti.create_return_label("FI-50001", "return-request-1")
    retry = posti.create_return_label("FI-50001", "return-request-1")
    other = posti.create_return_label("FI-50002", "return-request-2")

    assert first == retry  # layer 2: same idempotency key, same label
    assert other != first
