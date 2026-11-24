import pytest

from app.agent.tools import (
    NOT_FOUND,
    TOOL_SCHEMAS,
    TOOLS,
    ToolContext,
    check_return_eligibility,
    check_stock,
    get_order,
)
from app.repositories.order_repository import OrderRepository
from app.services.order_service import OrderService


def make_ctx(db, viewer) -> ToolContext:
    """Same wiring as production, on the in-memory test database."""
    return ToolContext(service=OrderService(OrderRepository(db), window_days=14), viewer=viewer)


# --- get_order ----------------------------------------------------------


def test_get_order_returns_owner_order_without_personal_data(db, owner):
    result = get_order(make_ctx(db, owner), "FI-10234")
    assert result["order_id"] == "FI-10234"
    assert result["status"] == "delivered"
    assert "customer_email" not in result
    assert "customer_name" not in result


def test_get_order_hides_other_customers_order(db, other_customer):
    assert get_order(make_ctx(db, other_customer), "FI-10234") == NOT_FOUND


@pytest.mark.parametrize("bad_id", ["", "FI 10234", "FI-1; DROP TABLE", "A" * 33])
def test_get_order_rejects_invalid_ids(db, owner, bad_id):
    assert "Invalid" in get_order(make_ctx(db, owner), bad_id)["error"]


# --- check_return_eligibility ----------------------------------------------


def test_eligibility_for_owner(db, owner):
    result = check_return_eligibility(make_ctx(db, owner), "FI-10234")
    assert result["order_id"] == "FI-10234"
    assert "eligible" in result
    assert result["reason"]


def test_eligibility_hides_other_customers_order(db, other_customer):
    assert check_return_eligibility(make_ctx(db, other_customer), "FI-10234") == NOT_FOUND


# --- check_stock -------------------------------------------------------


def test_check_stock_known_product_ignores_case_and_spaces(db, other_customer):
    result = check_stock(make_ctx(db, other_customer), " Wool Beanie")
    assert result["product"] == "wool beanie"
    assert result["in_stock"] is True
    assert result["quantity"] == 12


def test_check_stock_unknown_product_lists_known_products(db, other_customer):
    result = check_stock(make_ctx(db, other_customer), "Unicorn")
    assert "Unknown product" in result["error"]
    assert "wool beanie" in result["known_products"]


@pytest.mark.parametrize("bad_name", ["", "   ", "x" * 101])
def test_check_stock_rejects_invalid_names(db, owner, bad_name):
    assert check_stock(make_ctx(db, owner), bad_name) == {"error": "Invalid product name."}


# --- schemas --------------------------------------------------------------------


def test_every_schema_has_a_function_and_vice_versa():
    assert {s["function"]["name"] for s in TOOL_SCHEMAS} == set(TOOLS)
