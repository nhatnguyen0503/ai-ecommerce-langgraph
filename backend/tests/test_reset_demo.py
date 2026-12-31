from datetime import timedelta
from decimal import Decimal

from app.clock import utc_now_naive
from app.models import ChatThread, Order, Refund, ReturnRequest, User
from app.reset_demo import reset_demo
from app.seed import SAMPLE_ORDERS, seed


def _setup(db) -> int:
    """Demo users and orders with some activity, plus one order that is not a demo order."""
    for email in {o["customer_email"] for o in SAMPLE_ORDERS}:
        db.add(User(email=email, hashed_password="not-used", role="customer"))
    db.commit()
    seed(db)

    liisa = db.query(User).filter_by(email="liisa@example.fi").one()
    db.add(ReturnRequest(order_id="FI-10236", reason="Does not fit", amount_eur=Decimal("219")))
    db.add(Refund(order_id="FI-10236", amount_eur=Decimal("219"), reason="return"))
    db.add(ChatThread(id="00000000-0000-0000-0000-000000000001", user_id=liisa.id))
    db.get(Order, "FI-10236").status = "returned"
    db.add(Order(**{**SAMPLE_ORDERS[0], "id": "FI-99999", "customer_email": "x@example.fi"}))
    db.commit()
    return liisa.id


def test_reset_restores_the_demo_orders_and_removes_their_activity(empty_db):
    liisa_id = _setup(empty_db)

    counts = reset_demo(empty_db, apply=True)

    assert counts["return_requests"] == 1 and counts["refunds"] == 1
    assert counts["chat_threads"] == 1
    assert empty_db.query(ReturnRequest).count() == 0
    assert empty_db.query(Refund).count() == 0
    assert empty_db.query(ChatThread).count() == 0
    fi_10236 = empty_db.get(Order, "FI-10236")
    assert fi_10236.status == "delivered"
    assert fi_10236.user_id == liisa_id  # linked again by seed()
    assert utc_now_naive() - fi_10236.delivered_date < timedelta(days=8)  # fresh dates
    assert empty_db.get(Order, "FI-99999") is not None  # not a demo order: untouched
    assert empty_db.get(User, liisa_id) is not None  # users stay


def test_dry_run_changes_nothing(empty_db):
    _setup(empty_db)

    counts = reset_demo(empty_db, apply=False)

    assert counts["return_requests"] == 1  # it still reports what it would delete
    assert empty_db.query(ReturnRequest).count() == 1
    assert empty_db.get(Order, "FI-10236").status == "returned"
