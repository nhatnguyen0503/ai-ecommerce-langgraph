"""Refund graph: one customer turn through the whole graph, with a fake LLM and InMemorySaver.

Each test follows one path of the graph. Resuming after an admin decision is tested separately.
"""

from datetime import timedelta

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from app.agent.refund.context import GraphContext, Intent
from app.agent.refund.graph import build_graph
from app.agent.refund.nodes import memory_namespace
from app.clock import utc_now_naive
from app.models import Order, Refund, ReturnRequest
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


def add_order(
    db,
    owner,
    order_id: str,
    total: float,
    delivered_days_ago: int | None,
    status: str | None = None,
) -> None:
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
            status=status or ("delivered" if delivered else "in_transit"),
            order_date=now - timedelta(days=30),
            delivered_date=now - timedelta(days=delivered_days_ago) if delivered else None,
            user_id=owner.id,
        )
    )
    db.commit()


def make_context(db, viewer, llm, thread_id: str = "t-1") -> GraphContext:
    return GraphContext(
        service=OrderService(OrderRepository(db), window_days=14),
        viewer=viewer,
        llm=llm,
        thread_id=thread_id,
        refund_ceiling_eur=100.0,
    )


def run(
    db,
    viewer,
    llm: FakeSupportLLM,
    text: str = "hi",
    thread_id: str = "t-1",
    saver=None,
    store=None,
):  # noqa: E501
    """Run one customer turn. Returns (graph, config) so a test can inspect the saved state."""
    graph = build_graph(saver or InMemorySaver(), store)
    config = {"configurable": {"thread_id": thread_id}}
    ctx = make_context(db, viewer, llm, thread_id)
    graph.invoke({"messages": [HumanMessage(text)]}, config, context=ctx)
    return graph, config


def return_requests(db) -> int:
    return db.query(ReturnRequest).count()


def refunds(db) -> int:
    return db.query(Refund).count()


def ask_to_cancel(db, owner, order_id: str = "FI-30001"):
    """Customer turn: 'cancel my order'. Returns (llm, graph, config)."""
    llm = FakeSupportLLM(Intent(order_id=order_id, kind="cancel"))
    graph, config = run(db, owner, llm, f"Please cancel my order {order_id}")
    return llm, graph, config


def answer(db, owner, llm, graph, config, confirmed: bool) -> dict:
    """Customer turn: yes/no to the confirmation question."""
    return graph.invoke(
        Command(resume={"confirmed": confirmed}), config, context=make_context(db, owner, llm)
    )


# --- paths that finish without a pause -----------------------------------------------


def test_asks_for_an_order_id_when_none_is_given(db, owner):
    llm = FakeSupportLLM(Intent(order_id=None, kind="order_status"))

    graph, config = run(db, owner, llm, "Hello")

    snap = graph.get_state(config)
    assert snap.next == ()
    assert isinstance(snap.values["messages"][-1], AIMessage)
    assert "No order id" in llm.facts[0]


def test_status_question_skips_the_return_check(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=None)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="order_status"))

    graph, config = run(db, owner, llm, "Where is my order FI-30001?")

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values.get("eligibility") is None
    assert "in_transit" in llm.facts[0]
    assert "50.00 EUR" in llm.facts[0]  # amounts keep 2 decimals


def test_other_customers_order_is_treated_as_missing(db, owner, other_customer):
    add_order(db, owner, "FI-30001", total=219.0, delivered_days_ago=3)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))

    graph, config = run(db, other_customer, llm)

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values["order"] is None
    assert "No order" in llm.facts[0]
    assert return_requests(db) == 0  # nothing written for someone else's order


def test_undelivered_order_cannot_be_returned(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=None)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))

    graph, config = run(db, owner, llm)

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values["eligibility"]["eligible"] is False
    assert "not been delivered" in snap.values["eligibility"]["reason"]
    assert return_requests(db) == 0


def test_order_outside_the_return_window_is_refused(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=20)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))

    graph, config = run(db, owner, llm)

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values["eligibility"]["eligible"] is False
    assert return_requests(db) == 0


def test_small_refund_is_auto_approved(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=1)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))

    graph, config = run(db, owner, llm)

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values["approval_status"] == "auto_approved"
    assert "50.00" in snap.values["outcome_note"]
    request = db.get(ReturnRequest, snap.values["return_request_id"])
    assert request.status == "awaiting_return"
    assert snap.values["return_tracking_code"].startswith("JJFIRET")


def test_a_new_turn_forgets_the_last_turns_results(db, owner):
    add_order(db, owner, "FI-30001", total=29.9, delivered_days_ago=1)
    add_order(db, owner, "FI-30002", total=50.0, delivered_days_ago=None)  # in transit
    saver = InMemorySaver()  # same saver + same thread id = the same chat
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))
    run(db, owner, llm, "I want to return FI-30001", saver=saver)

    llm.intent = Intent(order_id="FI-30002", kind="order_status")
    graph, config = run(db, owner, llm, "Where is FI-30002?", saver=saver)

    facts = llm.facts[-1]
    assert "JJFIRET" not in facts
    assert "outcome=" not in facts
    assert "eligibility=" not in facts
    assert graph.get_state(config).values.get("return_tracking_code") is None


def test_the_order_is_remembered_when_the_next_message_names_none(db, owner):
    add_order(db, owner, "FI-30001", total=29.9, delivered_days_ago=1)
    saver = InMemorySaver()
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="order_status"))
    run(db, owner, llm, "Where is FI-30001?", saver=saver)

    llm.intent = Intent(order_id=None, kind="return")  # "Can I return it?"
    graph, config = run(db, owner, llm, "Can I return it?", saver=saver)

    values = graph.get_state(config).values
    assert values["order_id"] == "FI-30001"
    assert values["eligibility"]["eligible"] is True  # the remembered order was checked


def test_asking_to_return_the_same_order_again_opens_no_second_request(db, owner):
    add_order(db, owner, "FI-30001", total=29.9, delivered_days_ago=1)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))

    run(db, owner, llm, "I want to return FI-30001", thread_id="chat-1")
    run(db, owner, llm, "I want to return FI-30001", thread_id="chat-2")

    assert return_requests(db) == 1
    assert "already open" in llm.facts[-1]


def test_llm_never_sees_the_customers_name_or_email(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=1)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))

    run(db, owner, llm)

    assert llm.facts  # respond ran, so there is something to check
    for facts in llm.facts:
        assert CUSTOMER_NAME not in facts
        assert CUSTOMER_EMAIL not in facts


# --- path that pauses for a human --------------------------------------------------------


def test_large_refund_pauses_for_an_admin(db, owner):
    add_order(db, owner, "FI-30001", total=219.0, delivered_days_ago=3)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))

    graph, config = run(db, owner, llm)

    snap = graph.get_state(config)
    assert snap.next == ("wait_for_decision",)  # paused at interrupt()
    assert snap.values["approval_status"] == "pending"
    request = db.get(ReturnRequest, snap.values["return_request_id"])
    assert request.status == "pending"
    assert request.thread_id == "t-1"
    assert "NOT approved yet" in llm.facts[0]


# --- resuming after the admin decides ---


def test_interrupt_payload_has_only_ids_and_amount(db, owner):
    add_order(db, owner, "FI-30001", total=219.0, delivered_days_ago=3)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))

    graph, config = run(db, owner, llm)

    snap = graph.get_state(config)

    assert snap.next == ("wait_for_decision",)  # paused at interrupt()
    payload = snap.tasks[0].interrupts[0].value
    assert payload.keys() == {"type", "return_request_id", "order_id", "amount_eur"}
    assert payload["type"] == "admin_approval"
    assert payload["order_id"] == "FI-30001"
    assert payload["amount_eur"] == 219.0


def test_admin_approval_resumes_and_replies(db, owner, admin_user):
    add_order(db, owner, "FI-30001", total=219.0, delivered_days_ago=3)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))
    graph, config = run(db, owner, llm)
    request_id = graph.get_state(config).values["return_request_id"]

    # The admin API stores the decision first, then resumes the graph.
    ctx = make_context(db, owner, llm)
    ctx.service.decide_return_request(request_id, admin_user, approved=True)
    result = graph.invoke(Command(resume={"approved": True}), config, context=ctx)
    assert graph.get_state(config).next == ()  # finished, no longer paused
    assert result["approval_status"] == "approved"
    assert "approved" in result["outcome_note"]
    assert isinstance(result["messages"][-1], AIMessage)
    assert len(llm.facts) == 2  # acknowledge before the pause + respond after.
    assert return_requests(db) == 1  # no duplicate row on resume
    assert db.get(ReturnRequest, request_id).status == "awaiting_return"
    assert result["return_tracking_code"].startswith("JJFIRET")


def test_admin_rejection_resumes_and_replies(db, owner, admin_user):
    add_order(db, owner, "FI-30001", total=219.0, delivered_days_ago=3)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))
    graph, config = run(db, owner, llm)
    request_id = graph.get_state(config).values["return_request_id"]

    # The admin API stores the decision first, then resumes the graph.
    ctx = make_context(db, owner, llm)
    ctx.service.decide_return_request(request_id, admin_user, approved=False)
    result = graph.invoke(Command(resume={"approved": False}), config, context=ctx)

    assert graph.get_state(config).next == ()  # finished, no longer paused
    assert result["approval_status"] == "rejected"
    assert "rejected" in result["outcome_note"]
    assert isinstance(result["messages"][-1], AIMessage)
    assert len(llm.facts) == 2  # acknowledge before the pause + respond after.
    assert return_requests(db) == 1  # no duplicate row on resume
    assert db.get(ReturnRequest, request_id).status == "rejected"
    assert result.get("return_tracking_code") is None


def test_resume_works_with_a_new_graph_on_the_same_checkpointer(db, owner, admin_user):
    add_order(db, owner, "FI-30001", total=219.0, delivered_days_ago=3)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="return"))
    saver = InMemorySaver()  # shared storage, like Postgres in production
    graph_a, config = run(db, owner, llm, saver=saver)
    request_id = graph_a.get_state(config).values["return_request_id"]

    # "Restart": a brand-new graph object that only shares the checkpointer.
    graph_b = build_graph(saver)
    ctx = make_context(db, owner, llm)
    ctx.service.decide_return_request(request_id, admin_user, approved=True)
    result = graph_b.invoke(Command(resume={"approved": True}), config, context=ctx)

    assert graph_b.get_state(config).next == ()
    assert result["approval_status"] == "approved"
    assert return_requests(db) == 1


# --- routing by intent ---------------------------------------------------------------


def test_product_question_does_not_look_up_any_order(db, owner):
    llm = FakeSupportLLM(Intent(order_id=None, kind="product_question"))

    graph, config = run(db, owner, llm, "Do you have this jacket in size M?")

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values.get("order") is None
    assert "Product questions" in llm.facts[0]
    assert "order code" not in llm.facts[0]  # must not ask for an order code


def test_unclear_message_asks_what_the_customer_needs(db, owner):
    llm = FakeSupportLLM(Intent(order_id=None, kind="other"))

    graph, config = run(db, owner, llm, "Hello")

    snap = graph.get_state(config)
    assert snap.next == ()
    assert snap.values.get("order") is None
    assert "unclear" in llm.facts[0]


def test_other_request_with_an_order_id_looks_the_order_up(db, owner):
    add_order(db, owner, "FI-30001", total=29.9, delivered_days_ago=1)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind="other"))

    run(db, owner, llm, "How much was my order FI-30001?")

    assert "No order" not in llm.facts[0]
    assert "29.90 EUR" in llm.facts[0]


@pytest.mark.parametrize("kind", ["order_status", "cancel", "product_question"])
def test_only_a_return_request_can_create_a_return(db, owner, kind):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=1)
    llm = FakeSupportLLM(Intent(order_id="FI-30001", kind=kind))

    run(db, owner, llm)

    assert return_requests(db) == 0


# --- cancelling in chat -----------------------------------------


def test_cancel_pauses_for_customer_confirmation(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=None, status="processing")

    llm, graph, config = ask_to_cancel(db, owner)

    snap = graph.get_state(config)
    assert snap.next == ("confirm_cancel",)
    assert snap.interrupts[0].value == {
        "type": "customer_confirmation",
        "action": "cancel_order",
        "order_id": "FI-30001",
        "status": "processing",
    }
    assert refunds(db) == 0  # nothing happens before the customer says yes
    assert llm.facts == []  # respond has not run yet


def test_confirmed_cancel_before_shipping_refunds_at_once(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=None, status="processing")
    llm, graph, config = ask_to_cancel(db, owner)

    result = answer(db, owner, llm, graph, config, confirmed=True)

    assert graph.get_state(config).next == ()
    assert result["cancel_result"] == "cancelled"
    assert db.get(Order, "FI-30001").status == "cancelled"
    assert refunds(db) == 1
    assert "refunded" in llm.facts[0]


def test_confirmed_cancel_in_transit_waits_for_the_parcel(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=None)  # in transit
    llm, graph, config = ask_to_cancel(db, owner)

    result = answer(db, owner, llm, graph, config, confirmed=True)

    assert result["cancel_result"] == "cancellation_requested"
    assert refunds(db) == 0  # paid only when the parcel is back
    assert "Posti" in llm.facts[0]


def test_customer_can_keep_the_order(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=None, status="processing")
    llm, graph, config = ask_to_cancel(db, owner)

    result = answer(db, owner, llm, graph, config, confirmed=False)

    assert result["cancel_result"] is None
    assert db.get(Order, "FI-30001").status == "processing"
    assert refunds(db) == 0
    assert "chose to keep order FI-30001" in llm.facts[0]
    assert "order=" not in llm.facts[0]  # no order details that invite an excuse


def test_delivered_order_is_not_asked_to_cancel(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=2)

    llm, graph, config = ask_to_cancel(db, owner)

    snap = graph.get_state(config)
    assert snap.next == ()  # no confirmation question
    assert snap.values.get("cancel_confirmed") is None
    assert "offer a return" in llm.facts[0]


def test_already_cancelled_order_is_not_asked_again(db, owner):
    add_order(db, owner, "FI-30001", total=50.0, delivered_days_ago=None, status="cancelled")

    llm, graph, config = ask_to_cancel(db, owner)

    assert graph.get_state(config).next == ()
    assert "already cancelled" in llm.facts[0]


# --- long-term memory ----------------------------------------------------------------


def save_finnish(db, customer, store) -> FakeSupportLLM:
    llm = FakeSupportLLM(Intent(kind="other", preferred_language="Finnish"))
    run(db, customer, llm, "Please always answer me in Finnish", thread_id="t-1", store=store)
    return llm


def test_reply_language_is_remembered_in_a_new_thread(db, owner):
    store = InMemoryStore()
    llm = save_finnish(db, owner, store)
    assert "saved for all future chats" in llm.facts[-1]

    llm.intent = Intent(order_id="FI-10234", kind="order_status")
    run(db, owner, llm, "Where is FI-10234?", thread_id="t-2", store=store)

    assert "reply in Finnish" in llm.facts[-1]


def test_another_customer_does_not_get_the_language(db, owner, other_customer):
    store = InMemoryStore()
    save_finnish(db, owner, store)

    llm = FakeSupportLLM(Intent(kind="other"))
    run(db, other_customer, llm, "hi", thread_id="t-9", store=store)

    assert "Finnish" not in llm.facts[-1]


def test_forget_removes_the_language(db, owner):
    store = InMemoryStore()
    llm = save_finnish(db, owner, store)

    llm.intent = Intent(kind="other", forget_preferences=True)
    run(db, owner, llm, "Forget my preferences", thread_id="t-2", store=store)
    llm.intent = Intent(kind="other")
    run(db, owner, llm, "hi", thread_id="t-3", store=store)

    assert "Finnish" not in llm.facts[-1]
    assert store.get(memory_namespace(owner.id), "preferences") is None


def test_graph_without_a_store_still_replies(db, owner):
    llm = FakeSupportLLM(Intent(kind="other", preferred_language="Finnish"))

    run(db, owner, llm, "Please always answer me in Finnish")  # no store

    assert llm.facts  # respond ran
    assert "Finnish" not in llm.facts[-1]
