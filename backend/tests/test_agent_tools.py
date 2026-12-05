from app.agent.tools import (
    NOT_FOUND,
    TOOLS,
    OrderIdArgs,
    StockArgs,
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


# --- get_order --------------------------------------------------------------------


def test_get_order_returns_owner_order_without_personal_data(db, owner):
    result = get_order(make_ctx(db, owner), OrderIdArgs(order_id="fi-10234"))

    assert result["order_id"] == "FI-10234"
    assert result["status"] == "delivered"
    assert "customer_email" not in result
    assert "customer_name" not in result


def test_get_order_hides_other_customers_order(db, other_customer):
    result = get_order(make_ctx(db, other_customer), OrderIdArgs(order_id="FI-10234"))

    assert result == NOT_FOUND


# --- check_return_eligibility -------------------------------------------------------


def test_eligibility_for_owner(db, owner):
    result = check_return_eligibility(make_ctx(db, owner), OrderIdArgs(order_id="fi-10234"))

    assert result["order_id"] == "FI-10234"
    assert "eligible" in result
    assert result["reason"]


def test_eligibility_hides_other_customers_order(db, other_customer):
    result = check_return_eligibility(
        make_ctx(db, other_customer),
        OrderIdArgs(order_id="FI-10234"),
    )

    assert result == NOT_FOUND


# --- check_stock --------------------------------------------------------------------


def test_check_stock_known_product_ignores_case_and_spaces(db, owner):
    result = check_stock(make_ctx(db, owner), StockArgs(product_name="  Wool Beanie "))

    assert result["product"] == "wool beanie"
    assert result["in_stock"] is True
    assert result["quantity"] == 12


def test_check_stock_unknown_product_lists_known_products(db, owner):
    result = check_stock(make_ctx(db, owner), StockArgs(product_name="Unicorn"))

    assert "Unknown product" in result["error"]
    assert "wool beanie" in result["known_products"]


# --- schemas generated from the Pydantic models --------------------------------------


def test_get_order_schema_comes_from_the_model():
    params = TOOLS["get_order"].schema()["function"]["parameters"]

    assert params["required"] == ["order_id"]
    assert params["properties"]["order_id"]["pattern"] == "^[A-Za-z0-9-]{1,32}$"
    assert params["additionalProperties"] is False  # extra="forbid"


def test_check_stock_schema_tells_the_llm_the_length_limit():
    params = TOOLS["check_stock"].schema()["function"]["parameters"]

    assert params["properties"]["product_name"]["maxLength"] == 100
