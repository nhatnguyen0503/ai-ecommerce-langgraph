import json
from dataclasses import replace

import pytest

from app.agent.loop import run_tool
from app.agent.tools import TOOLS, ToolContext
from app.repositories.order_repository import OrderRepository
from app.services.order_service import OrderService


def make_ctx(db, viewer) -> ToolContext:
    return ToolContext(service=OrderService(OrderRepository(db), window_days=14), viewer=viewer)


def test_runs_a_known_tool(db, owner):
    result = run_tool(make_ctx(db, owner), "get_order", json.dumps({"order_id": "FI-10234"}))

    assert result["order_id"] == "FI-10234"


def test_unknown_tool_lists_available_tools(db, owner):
    result = run_tool(make_ctx(db, owner), "find_order", "{}")

    assert "Unknown tool" in result["error"]
    assert "get_order" in result["error"]


@pytest.mark.parametrize(
    "arguments",
    [
        '{"order_id": "FI-10234"',  # broken JSON
        "not json",  # not JSON at all
        '["FI-10234"]',  # JSON, but not an object
        '{"id": "FI-10234"}',  # wrong field name
        "{}",  # missing field
        '{"order_id": 10234}',  # wrong type
        '{"order_id": "FI-10234", "x": 1}',  # extra field (extra="forbid")
        '{"order_id": ""}',  # empty
        '{"order_id": "FI 10234"}',  # space inside
        '{"order_id": "FI-1; DROP TABLE"}',  # injection attempt
        json.dumps({"order_id": "A" * 33}),  # too long
    ],
)
def test_invalid_order_arguments_are_rejected_before_the_tool_runs(db, owner, arguments):
    result = run_tool(make_ctx(db, owner), "get_order", arguments)

    assert result["error"].startswith("Invalid arguments for get_order")


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_invalid_product_names_are_rejected(db, owner, name):
    result = run_tool(make_ctx(db, owner), "check_stock", json.dumps({"product_name": name}))

    assert result["error"].startswith("Invalid arguments for check_stock")


def test_error_message_does_not_echo_the_input(db, owner):
    result = run_tool(make_ctx(db, owner), "get_order", '{"order_id": "FI-1; DROP TABLE"}')

    assert "DROP TABLE" not in result["error"]


def test_tool_crash_is_logged_but_not_leaked(db, owner, caplog, monkeypatch):
    def boom(ctx, args):
        raise RuntimeError("database is down")

    # Replace get_order's function for this test only; monkeypatch restores it afterwards.
    monkeypatch.setitem(TOOLS, "get_order", replace(TOOLS["get_order"], func=boom))

    result = run_tool(make_ctx(db, owner), "get_order", json.dumps({"order_id": "FI-10234"}))

    assert result == {"error": "The tool failed. Please try again later."}
    assert "database is down" not in result["error"]  # internal detail not sent to the LLM
    assert "Tool get_order failed" in caplog.text  # but it is in our logs


@pytest.mark.parametrize(
    "bad",
    [
        {"postal_code": "0053"},  # only 4 digits
        {"postal_code": "00530x"},  # has letters
        {"city": "H"},  # 1 character, too short
        {"street": "Main <script>"},  # has special characters
    ],
)
def test_invalid_addresses_are_rejected(db, owner, bad):
    # 1. Start from a CORRECT address
    args = {
        "order_id": "FI-10234",
        "street": "Hämeentie 10",
        "postal_code": "00530",
        "city": "Helsinki",
    }
    # 2. Break ONE field (from the list above)
    args.update(bad)
    # 3. Send it like the LLM would: as a JSON string, through run_tool
    result = run_tool(make_ctx(db, owner), "change_delivery_address", json.dumps(args))
    # 4. It must be rejected by Pydantic, before the tool even runs
    assert result["error"].startswith("Invalid arguments for change_delivery_address")
