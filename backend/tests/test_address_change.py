from datetime import datetime

import pytest
from sqlalchemy import func, select

from app.agent.tools import AddressArgs, ToolContext, change_delivery_address
from app.models import Order, OrderEvent
from app.repositories.order_repository import OrderRepository
from app.services.order_service import (
    Address,
    AddressChangeNotAllowedError,
    OrderNotFoundError,
    OrderService,
)

OLD = Address(street="Mannerheimintie 1 A 5", postal_code="00100", city="Helsinki")
NEW = Address(street="Hämeentie 10", postal_code="00530", city="Helsinki")


def add_order(db, owner, order_id: str, status: str) -> Order:
    order = Order(
        id=order_id,
        customer_name="Owner",
        customer_email="owner@test.fi",
        items=[],
        total_amount=10.0,
        status=status,
        order_date=datetime(2026, 12, 1),
        delivered_date=None,
        user_id=owner.id,
        shipping_street=OLD.street,
        shipping_postal_code=OLD.postal_code,
        shipping_city=OLD.city,
    )
    db.add(order)
    db.commit()
    return order


def service(db) -> OrderService:
    return OrderService(OrderRepository(db), window_days=14)


def events(db) -> int:
    return db.scalar(select(func.count()).select_from(OrderEvent))


def test_changes_the_address_and_records_an_event(db, owner):
    add_order(db, owner, "FI-20001", "processing")

    changed = service(db).change_shipping_address("FI-20001", owner, NEW)

    assert changed is True
    order = db.get(Order, "FI-20001")
    assert (order.shipping_street, order.shipping_postal_code) == ("Hämeentie 10", "00530")
    event = db.scalar(select(OrderEvent))
    assert event.event_type == "address_changed"
    assert event.actor_user_id == owner.id
    assert event.details["old"]["street"] == "Mannerheimintie 1 A 5"
    assert event.details["new"]["postal_code"] == "00530"


def test_same_address_twice_changes_nothing_the_second_time(db, owner):
    add_order(db, owner, "FI-20001", "processing")
    service(db).change_shipping_address("FI-20001", owner, NEW)

    changed_again = service(db).change_shipping_address("FI-20001", owner, NEW)

    assert changed_again is False
    assert events(db) == 1  # idempotent: still only one audit row


def test_cannot_change_once_at_the_pickup_point(db, owner):
    add_order(db, owner, "FI-20001", "ready_for_pickup")

    with pytest.raises(AddressChangeNotAllowedError):
        service(db).change_shipping_address("FI-20001", owner, NEW)

    assert db.get(Order, "FI-20001").shipping_street == OLD.street  # unchanged
    assert events(db) == 0  # no audit row


@pytest.mark.parametrize("status", ["processing", "in_transit"])
def test_both_early_statuses_allow_a_change(db, owner, status):
    add_order(db, owner, "FI-20001", status)

    assert service(db).change_shipping_address("FI-20001", owner, NEW) is True


def test_other_customer_cannot_change_the_address(db, owner, other_customer):
    add_order(db, owner, "FI-20001", "processing")

    with pytest.raises(OrderNotFoundError):
        service(db).change_shipping_address("FI-20001", other_customer, NEW)

    assert events(db) == 0


def test_tool_explains_why_the_address_cannot_change(db, owner):
    add_order(db, owner, "FI-20001", "ready_for_pickup")
    ctx = ToolContext(service=service(db), viewer=owner)
    args = AddressArgs(
        order_id="FI-20001", street="Hämeentie 10", postal_code="00530", city="Helsinki"
    )

    result = change_delivery_address(ctx, args)

    assert "pickup point" in result["error"]
    assert result["status"] == "ready_for_pickup"
