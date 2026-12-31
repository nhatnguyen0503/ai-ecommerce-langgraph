import pytest

from app.create_user import create_user
from app.models import Order
from app.security import verify_password
from app.seed import SAMPLE_ORDERS

GOOD_PASSWORD = "correct-horse-battery"


def test_creates_user_with_normalized_email_and_hashed_password(empty_db):
    user = create_user(empty_db, "  Admin@Demo.FI ", password=GOOD_PASSWORD, role="admin")

    assert user.id is not None
    assert user.email == "admin@demo.fi"
    assert user.role == "admin"
    assert user.hashed_password != GOOD_PASSWORD
    assert verify_password(GOOD_PASSWORD, user.hashed_password)


def test_rejects_duplicate_email(empty_db):
    create_user(empty_db, "aino@example.fi", password=GOOD_PASSWORD, role="customer")

    with pytest.raises(ValueError, match="already exists"):
        create_user(empty_db, "AINO@example.fi", password=GOOD_PASSWORD, role="customer")


def test_rejects_short_password(empty_db):
    with pytest.raises(ValueError, match="characters"):
        create_user(empty_db, "aino@example.fi", "short", "customer")


def test_rejects_unknown_role(empty_db):
    with pytest.raises(ValueError, match="Role"):
        create_user(empty_db, "aino@example.fi", password=GOOD_PASSWORD, role="superuser")


def test_rejects_invalid_email(empty_db):
    with pytest.raises(ValueError, match="email"):
        create_user(empty_db, "not-an-email", password=GOOD_PASSWORD, role="customer")


def test_error_message_never_contains_the_password(empty_db):
    secret = "tiny-secret"  # 11 chars: too short, so an error is raised
    with pytest.raises(ValueError) as exc:
        create_user(empty_db, "aino@example.fi", password=secret, role="customer")

    assert secret not in str(exc.value)


def _order(order_id: str, email: str, user_id: int | None = None) -> Order:
    data = {**SAMPLE_ORDERS[0], "id": order_id, "customer_email": email}
    return Order(**data, user_id=user_id)


def test_links_existing_orders_with_the_same_email(empty_db):
    empty_db.add(_order("FI-90001", "new@example.fi"))
    empty_db.commit()

    user = create_user(empty_db, "new@example.fi", "a-long-password", "customer")

    assert empty_db.get(Order, "FI-90001").user_id == user.id


def test_does_not_take_orders_that_already_have_an_owner(empty_db):
    owner = create_user(empty_db, "owner@example.fi", "a-long-password", "customer")
    empty_db.add(_order("FI-90002", "new@example.fi", user_id=owner.id))
    empty_db.commit()

    create_user(empty_db, "new@example.fi", "a-long-password", "customer")

    assert empty_db.get(Order, "FI-90002").user_id == owner.id
