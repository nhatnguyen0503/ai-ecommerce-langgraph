"""Refund graph: one customer turn through the whole graph, with a fake LLM and InMemorySaver.

Each test follows one path of the graph. Resuming after an admin decision is tested separately.
"""

from datetime import timedelta

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.refund.context import GraphContext, Intent
from app.agent.refund.graph import build_graph
from app.clock import utc_now_naive
from app.models import Order, ReturnRequest
from app.repositories.order_repository import OrderRepository
from app.services.order_service import OrderService

CUSTOMER_NAME = "Owner"
CUSTOMER_EMAIL = "owner@test.fi"


# --- test doubles and helpers -----------------------------------------------------


class FakeSupportLLM:
    """Scripted LLM: returns a fixed intent and records the facts it was given."""

    def __init__(self, intent: Intent) -> None:
        self.intent = intent
        self.facts: list[str] = []

    def extract_intent(self, messages):
        return self.intent

    def write_reply(self, messages, facts: str) -> str:
        self.facts.append(facts)
        return "reply"


def add_order(db, owner, order_id: str, total: float, delivered_days_ago: int | None) -> None:
    """An order owned by `owner`. delivered_days_ago=None means it is still in transit."""
    now = utc_now_naive()
    delivered = delivered_days_ago is not None
    db.add(
        Order(
            id=order_id,
            customer_name=CUSTOMER_NAME,
            customer_email=CUSTOMER_EMAIL,
            items=[],
            total_amount=total,
            status="delivered" if delivered else "in_transit",
            order_date=now - timedelta(days=30),
            delivered_date=now - timedelta(days=delivered_days_ago) if delivered else None,
            user_id=owner.id,
        )
    )
    db.commit()


def run(db, viewer, llm: FakeSupportLLM, text: str = "hi", thread_id: str = "t-1"):
    """Run one customer turn. Returns (graph, config) so a test can inspect the saved state."""
    graph = build_graph(InMemorySaver())
    config = {"configurable": {"thread_id": thread_id}}
    ctx = GraphContext(
        service=OrderService(OrderRepository(db), window_days=14),
        viewer=viewer,
        llm=llm,
        thread_id=thread_id,
        refund_ceiling_eur=100.0,
    )
    graph.invoke({"messages": [HumanMessage(text)]}, config, context=ctx)
    return graph, config


def return_requests(db) -> int:
    return db.query(ReturnRequest).count()


# --- paths that finish without a pause -----------------------------------------------


def test_asks_for_an_order_id_when_none_is_given(db, owner):
    llm = FakeSupportLLM(Intent(order_id=None, wants_return=False))

    graph, config = run(db, owner, llm, "Hello")

    snap = graph.get_state(config)
    assert snap.next == ()
    assert isinstance(snap.values["messages"][-1], AIMessage)
    assert "No order id" in llm.facts[0]


def test_status_question_skips_the_return_check(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=None)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", wants_return=False))

    graph, config = run(db, owner, llm, "Where is my order FI-30001?")

    snap = graph.get_state(config)
    assert snap.next == ()
    assert "eligibility" not in snap.values  # lookup_order -> respond, no 14-day check
    assert "in_transit" in llm.facts[0]


def test_other_customers_order_is_treated_as_missing(db, owner, other_customer):
    add_order(db, owner, "FI-30001", total=219.0, delivered_days_ago=3)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", wants_return=True))

    graph, config = run(db, other_customer, llm)

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values["order"] is None
    assert "No order" in llm.facts[0]
    assert return_requests(db) == 0  # nothing written for someone else's order


def test_undelivered_order_cannot_be_returned(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=None)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", wants_return=True))

    graph, config = run(db, owner, llm)

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values["eligibility"]["eligible"] is False
    assert "not been delivered" in snap.values["eligibility"]["reason"]
    assert return_requests(db) == 0


def test_order_outside_the_return_window_is_refused(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=20)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", wants_return=True))

    graph, config = run(db, owner, llm)

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values["eligibility"]["eligible"] is False
    assert return_requests(db) == 0


def test_small_refund_is_auto_approved(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=1)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", wants_return=True))

    graph, config = run(db, owner, llm)

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values["approval_status"] == "auto_approved"
    assert "50.00" in snap.values["outcome_note"]
    request = db.get(ReturnRequest, snap.values["return_request_id"])
    assert request.status == "auto_approved"


def test_llm_never_sees_the_customers_name_or_email(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=1)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", wants_return=True))

    run(db, owner, llm)

    assert llm.facts  # respond ran, so there is something to check
    for facts in llm.facts:
        assert CUSTOMER_NAME not in facts
        assert CUSTOMER_EMAIL not in facts


# --- path that pauses for a human --------------------------------------------------------


def test_large_refund_pauses_for_an_admin(db, owner):
    add_order(db, owner, "FI-30001", total=219.0, delivered_days_ago=3)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", wants_return=True))

    graph, config = run(db, owner, llm)

    snap = graph.get_state(config)
    assert snap.next == ("wait_for_decision",)  # paused at interrupt()
    assert snap.values["approval_status"] == "pending"
    request = db.get(ReturnRequest, snap.values["return_request_id"])
    assert request.status == "pending"
    assert request.thread_id == "t-1"
    assert llm.facts == []  # respond has not run yet
