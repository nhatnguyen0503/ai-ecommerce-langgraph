import json

import pytest

from app.agent.loop import run_tool
from app.agent.tools import ToolContext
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


@pytest.mark.parametrize("bad_json", ['{"order_id": "FI-10234"', "not json"])
def test_invalid_json(db, owner, bad_json):
    assert "not valid JSON" in run_tool(make_ctx(db, owner), "get_order", bad_json)["error"]


def test_arguments_must_be_a_json_object(db, owner):
    # Valid JSON, but a list instead of {"order_id": ...}
    result = run_tool(make_ctx(db, owner), "get_order", '["FI-10234"]')

    assert "JSON object" in result["error"]


def test_wrong_argument_name(db, owner):
    # The schema says "order_id", the model sent "id"
    result = run_tool(make_ctx(db, owner), "get_order", '{"id": "FI-10234"}')

    assert "Wrong arguments" in result["error"]


def test_missing_argument(db, owner):
    # get_order needs order_id, nothing was sent
    result = run_tool(make_ctx(db, owner), "get_order", "{}")

    assert "Wrong arguments" in result["error"]


def test_tool_crash_is_logged_but_not_leaked(db, owner, caplog):
    # Wrong type: 10234 is an int, so order_id.strip() fails inside the tool
    result = run_tool(make_ctx(db, owner), "get_order", '{"order_id": 10234}')

    assert result == {"error": "The tool failed. Please try again later."}
    assert "Tool get_order failed" in caplog.text
