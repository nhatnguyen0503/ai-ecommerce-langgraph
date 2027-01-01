from decimal import Decimal

import pytest

from app.models import ReturnRequest
from app.repositories.order_repository import OrderRepository
from app.services.order_service import (
    OrderNotFoundError,
    OrderService,
    ReturnRequestNotPendingError,
)
from tests.conftest import NOW


def service(db) -> OrderService:
    return OrderService(OrderRepository(db), window_days=14)


def open_request(db, viewer, status: str = "pending") -> ReturnRequest:
    """FI-10234 (29.90 EUR) belongs to the `owner` fixture."""
    return service(db).open_return_request(
        "FI-10234", viewer, reason="Too small", thread_id="thread-1", status=status
    )


# --- open_return_request --------------------------------------------------------------
def test_open_return_request_uses_the_order_total(db, owner):
    request = open_request(db, owner)

    assert request.id is not None
    assert request.amount_eur == Decimal("29.90")
    assert request.thread_id == "thread-1"
    assert request.status == "pending"


def test_other_customers_cannot_open_a_request(db, other_customer):
    with pytest.raises(OrderNotFoundError):
        open_request(db, other_customer)

    assert db.query(ReturnRequest).count() == 0


# --- decide_return_request --------------------------------------------------------------


def test_admin_approves_a_pending_request(db, owner, admin_user):
    request = open_request(db, owner)

    service(db).decide_return_request(request.id, admin_user, True)

    db.refresh(request)
    assert request.status == "approved"
    assert request.decided_by_user_id == admin_user.id
    assert request.decided_at is not None


def test_a_request_can_only_be_decided_once(db, owner, admin_user):
    request = open_request(db, owner)

    service(db).decide_return_request(request.id, admin_user, True)

    with pytest.raises(ReturnRequestNotPendingError):
        service(db).decide_return_request(request.id, admin_user, False)

    db.refresh(request)
    assert request.status == "approved"


@pytest.mark.parametrize("approved", [True, False])
def test_auto_approved_request_cannot_be_decided(db, owner, admin_user, approved):
    request = open_request(db, owner, status="auto_approved")

    with pytest.raises(ReturnRequestNotPendingError):
        service(db).decide_return_request(request.id, admin_user, approved=approved)

    db.refresh(request)
    assert request.status == "auto_approved"  # unchanged
    assert request.decided_by_user_id is None  # nobody "decided" it


def test_unknown_request_id_is_rejected(db, admin_user):
    with pytest.raises(ReturnRequestNotPendingError):
        service(db).decide_return_request(9999, admin_user, True)


# --- one open return per order -------------------------------------------------------
def test_order_with_an_open_return_is_not_eligible_again(db, owner):
    open_request(db, owner, status="auto_approved")

    result = service(db).get_return_eligibility("FI-10234", viewer=owner, now=NOW)

    assert result["eligible"] is False
    assert "already open" in result["reason"]


def test_a_rejected_return_can_be_requested_again(db, owner):
    request = open_request(db, owner, status="pending")
    request.status = "rejected"
    db.commit()

    result = service(db).get_return_eligibility("FI-10234", viewer=owner, now=NOW)

    assert result["eligible"] is True
