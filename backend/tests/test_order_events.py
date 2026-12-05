import pytest
from sqlalchemy.exc import IntegrityError

from app.models import OrderEvent


def test_order_event_is_saved_with_defaults(db, owner):
    event = OrderEvent(
        order_id="FI-10234",
        event_type="address_changed",
        actor_user_id=owner.id,
        details={
            "old": {"street": "Mannerheimintie 1 A 5", "postal_code": "00100", "city": "Helsinki"},
            "new": {"street": "Hämeentie 10", "postal_code": "00530", "city": "Helsinki"},
        },
    )
    db.add(event)
    db.commit()
    db.refresh(event)

    assert event.id is not None  # the database assigned a primary key
    assert event.created_at is not None  # server_default filled the timestamp
    assert event.details["new"]["postal_code"] == "00530"  # JSON round-trip works


def test_unknown_event_type_is_rejected_by_the_database(db, owner):
    db.add(
        OrderEvent(
            order_id="FI-10234",
            event_type="hacked",
            actor_user_id=owner.id,
            details={},
        )
    )

    with pytest.raises(IntegrityError):
        db.commit()
