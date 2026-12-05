import copy
import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select

from app.agent.loop import (
    DECLINED,
    GIVE_UP_REPLY,
    SYSTEM_PROMPT,
    PendingAction,
    resume_agent,
    run_agent,
)
from app.agent.tools import NOT_FOUND, ToolContext
from app.models import Order, OrderEvent
from app.repositories.order_repository import OrderRepository
from app.services.order_service import OrderService

# --- fake LLM -------------------------------------------------------------------


def text(content: str) -> SimpleNamespace:
    """A model reply with plain text and no tool calls."""
    return SimpleNamespace(content=content, tool_calls=None)


def call(name: str, args: dict[str, Any] | str, call_id: str = "call_1") -> SimpleNamespace:
    """One tool call. args may be a dict (sent as JSON) or a raw string (to fake broken JSON)."""
    arguments = args if isinstance(args, str) else json.dumps(args)
    return SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=arguments))


def tools(*calls: SimpleNamespace) -> SimpleNamespace:
    """A model reply that only asks for tool calls."""
    return SimpleNamespace(content=None, tool_calls=list(calls))


class FakeLLM:
    """Stands in for the Groq client: returns scripted replies, records what it was sent."""

    def __init__(self, *replies: SimpleNamespace) -> None:
        self.replies = list(replies)
        self.requests: list[list[dict[str, Any]]] = []  # the messages of every call
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> SimpleNamespace:
        # deepcopy: run_agent keeps appending to the same list, we want a snapshot
        self.requests.append(copy.deepcopy(kwargs["messages"]))
        message = self.replies.pop(0)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)],
            usage=SimpleNamespace(total_tokens=10),
        )


# --- helpers --------------------------------------------------------------------


def make_ctx(db, viewer) -> ToolContext:
    return ToolContext(service=OrderService(OrderRepository(db), window_days=14), viewer=viewer)


def start(question: str) -> list[Any]:
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": question}]


# --- tests ----------------------------------------------------------------------


def test_answers_without_tools(db, owner):
    llm = FakeLLM(text("Hello! How can I help?"))
    messages = start("Hi")

    answer = run_agent(llm, "fake-model", make_ctx(db, owner), messages)

    assert answer == "Hello! How can I help?"
    assert len(llm.requests) == 1  # one LLM call
    assert [m["role"] for m in messages] == ["system", "user", "assistant"]


def test_calls_a_tool_then_answers(db, owner):
    llm = FakeLLM(
        tools(call("get_order", {"order_id": "FI-10234"}, call_id="call_A")),
        text("Your order was delivered."),
    )
    messages = start("Where is FI-10234?")

    answer = run_agent(llm, "fake-model", make_ctx(db, owner), messages)

    assert answer == "Your order was delivered."
    assert len(llm.requests) == 2
    tool_msg = messages[3]  # system, user, assistant, TOOL
    assert tool_msg["role"] == "tool"
    assert tool_msg["tool_call_id"] == "call_A"  # paired with the request
    assert json.loads(tool_msg["content"])["status"] == "delivered"  # real data from the DB
    assert llm.requests[1][-1] == tool_msg  # the 2nd call SAW the result


def test_model_fixes_a_wrong_argument_name(db, owner):
    llm = FakeLLM(
        tools(call("get_order", {"id": "FI-10234"}, call_id="call_1")),  # wrong name
        tools(call("get_order", {"order_id": "FI-10234"}, call_id="call_2")),  # fixed
        text("It was delivered."),
    )
    messages = start("Where is FI-10234?")

    answer = run_agent(llm, "fake-model", make_ctx(db, owner), messages)

    assert answer == "It was delivered."
    first_tool_result = json.loads(llm.requests[1][-1]["content"])
    assert "Invalid arguments" in first_tool_result["error"]  # the model was told what was wrong


def test_gives_up_after_max_iterations(db, owner):
    # The model keeps asking for a tool and never writes an answer
    stock = call("check_stock", {"product_name": "Wool Beanie"})
    llm = FakeLLM(tools(stock), tools(stock), tools(stock))
    messages = start("Is the beanie in stock?")
    answer = run_agent(llm, "fake-model", make_ctx(db, owner), max_iterations=3, messages=messages)
    assert answer == GIVE_UP_REPLY
    assert len(llm.requests) == 3


def test_runs_parallel_tool_calls_in_order(db, owner):
    # One model reply asks for TWO tools at once.
    llm = FakeLLM(
        tools(
            call("get_order", {"order_id": "FI-10234"}, call_id="call_A"),
            call("check_stock", {"product_name": "Wool Beanie"}, call_id="call_B"),
        ),
        text("Delivered, and the beanie is in stock."),
    )
    messages = start("Where is FI-10234 and is the beanie in stock?")

    answer = run_agent(llm, "fake-model", make_ctx(db, owner), messages)

    assert answer == "Delivered, and the beanie is in stock."
    tool_msgs = messages[3:5]  # system, user, assistant, TOOL, TOOL, assistant
    assert [m["role"] for m in tool_msgs] == ["tool", "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["call_A", "call_B"]
    assert json.loads(tool_msgs[1]["content"])["quantity"] == 12


def test_other_customer_gets_not_found_from_the_tool(db, other_customer):
    # Even if the model asks for someone else's order, the tool refuses.
    llm = FakeLLM(
        tools(call("get_order", {"order_id": "FI-10234"})),
        text("I could not find that order."),
    )
    messages = start("Show me order FI-10234")

    run_agent(llm, "fake-model", make_ctx(db, other_customer), messages)

    assert json.loads(messages[3]["content"]) == NOT_FOUND


def test_logs_steps_without_arguments(db, owner, caplog):
    caplog.set_level("INFO")
    llm = FakeLLM(
        tools(call("get_order", {"order_id": "FI-10234"})),
        text("Delivered."),
    )

    run_agent(llm, "fake-model", make_ctx(db, owner), start("Where is FI-10234?"))

    assert "agent tool name=get_order" in caplog.text
    assert "agent done iterations=2 total_tokens=20" in caplog.text
    assert "FI-10234" not in caplog.text  # no tool arguments in the logs


def add_processing_order(db, owner) -> None:
    db.add(
        Order(
            id="FI-20001",
            customer_name="Owner",
            customer_email="owner@test.fi",
            items=[],
            total_amount=10.0,
            status="processing",
            order_date=datetime(2026, 12, 1),
            delivered_date=None,
            user_id=owner.id,
            shipping_street="Mannerheimintie 1 A 5",
            shipping_postal_code="00100",
            shipping_city="Helsinki",
        )
    )
    db.commit()


NEW_ADDRESS = {
    "order_id": "FI-20001",
    "street": "Hämeentie 10",
    "postal_code": "00530",
    "city": "Helsinki",
}


def test_write_tool_pauses_without_changing_anything(db, owner):
    add_processing_order(db, owner)
    llm = FakeLLM(tools(call("change_delivery_address", NEW_ADDRESS, call_id="call_W")))
    messages = start("Change the address of FI-20001 to Hämeentie 10, 00530 Helsinki")

    reply = run_agent(llm, "fake-model", make_ctx(db, owner), messages)

    assert isinstance(reply, PendingAction)
    assert reply.call_id == "call_W"
    assert "Hämeentie 10, 00530 Helsinki" in reply.summary
    assert db.get(Order, "FI-20001").shipping_street == "Mannerheimintie 1 A 5"  # not yet
    assert len(llm.requests) == 1


def test_approved_change_is_applied_and_the_model_answers(db, owner):
    add_processing_order(db, owner)
    llm = FakeLLM(
        tools(call("change_delivery_address", NEW_ADDRESS, call_id="call_W")),
        text("Done, the address is updated."),
    )
    messages = start("Change the address of FI-20001 to Hämeentie 10, 00530 Helsinki")
    ctx = make_ctx(db, owner)
    pending = run_agent(llm, "fake-model", ctx, messages)
    assert isinstance(pending, PendingAction)

    reply = resume_agent(llm, "fake-model", ctx, messages, pending, approved=True)

    assert reply == "Done, the address is updated."
    assert db.get(Order, "FI-20001").shipping_street == "Hämeentie 10"
    assert db.scalar(select(OrderEvent)) is not None  # audited
    tool_msg = llm.requests[1][-1]  # what the model saw on resume
    assert tool_msg["tool_call_id"] == "call_W"


def test_declined_change_changes_nothing(db, owner):
    add_processing_order(db, owner)
    llm = FakeLLM(
        tools(call("change_delivery_address", NEW_ADDRESS, call_id="call_W")),
        text("Okay, I did not change anything."),
    )
    messages = start("Change the address of FI-20001 to Hämeentie 10, 00530 Helsinki")
    ctx = make_ctx(db, owner)
    pending = run_agent(llm, "fake-model", ctx, messages)
    assert isinstance(pending, PendingAction)

    reply = resume_agent(llm, "fake-model", ctx, messages, pending, approved=False)

    assert reply == "Okay, I did not change anything."
    assert db.get(Order, "FI-20001").shipping_street == "Mannerheimintie 1 A 5"  # unchanged
    assert db.scalar(select(OrderEvent)) is None  # no audit row
    assert json.loads(llm.requests[1][-1]["content"]) == DECLINED  # model was told


def test_invalid_write_arguments_do_not_ask_the_customer(db, owner):
    add_processing_order(db, owner)
    bad = {**NEW_ADDRESS, "postal_code": "0053"}  # 4 digits
    llm = FakeLLM(
        tools(call("change_delivery_address", bad)),
        text("That postal code looks wrong, please check it."),
    )
    messages = start("Change FI-20001 to Hämeentie 10, 0053 Helsinki")

    reply = run_agent(llm, "fake-model", make_ctx(db, owner), messages)

    assert isinstance(reply, str)  # no PendingAction: nothing to confirm
    assert "Invalid arguments" in json.loads(messages[3]["content"])["error"]
