"""Tools the support agent can call.
Each tool is a plain function:
(ToolContext, validated Pydantic args) -> JSON-serializable dict.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from groq.types.chat import ChatCompletionToolParam
from pydantic import BaseModel, ConfigDict, Field

from app.models import User
from app.services.order_service import (
    Address,
    AddressChangeNotAllowedError,
    OrderNotFoundError,
    OrderService,
)

NOT_FOUND = {"error": "Order not found."}


class ToolArgs(BaseModel):
    """Base for tool argument: trim strings, reject unknown fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OrderIdArgs(ToolArgs):
    order_id: str = Field(
        pattern=r"^[A-Za-z0-9-]{1,32}$",
        description="Order id such as FI-10234.",
    )


class AddressArgs(OrderIdArgs):
    street: str = Field(
        min_length=3,
        max_length=100,
        pattern=r"^[\w .,'/-]+$",
        description="Street and house number, for example Hämeentie 10 B 12.",
    )
    postal_code: str = Field(
        pattern=r"^\d{5}$",
        description="Finnish postal code, 5 digits, for example 00530.",
    )
    city: str = Field(
        min_length=2,
        max_length=50,
        pattern=r"^[\w .'-]+$",
        description="City, for example Helsinki.",
    )


class StockArgs(ToolArgs):
    product_name: str = Field(
        min_length=1,
        max_length=100,
        description="Product name, for example Wool Beanie.",
    )


@dataclass(frozen=True)
class ToolContext:
    service: OrderService
    viewer: User


ToolResult = dict[str, Any]


def get_order(ctx: ToolContext, args: OrderIdArgs) -> ToolResult:
    """Status, Items and dates of one order the viewer may see."""
    try:
        order = ctx.service.get_order_for(args.order_id, ctx.viewer)
    except OrderNotFoundError:
        return NOT_FOUND
    return {
        "order_id": order.id,
        "status": order.status,
        "warehouse": order.warehouse,
        "items": order.items,
        "total_amount": order.total_amount,
        "currency": order.currency,
        "order_date": order.order_date.date().isoformat(),
        "delivered_date": order.delivered_date.date().isoformat() if order.delivered_date else None,
        # no customer name / email: the LLM does not need personal data
    }


def check_return_eligibility(ctx: ToolContext, args: OrderIdArgs) -> ToolResult:
    """Is the order inside the return window? Decided in code, not by the LLM."""
    try:
        result = ctx.service.get_return_eligibility(args.order_id, viewer=ctx.viewer)
    except OrderNotFoundError:
        return NOT_FOUND
    return {
        "order_id": args.order_id.upper(),
        "eligible": result["eligible"],
        "days_since_delivery": result["days_since_delivery"],
        "reason": result["reason"],
    }


# Mock stock, keyed by lower-case product name (the shop has no inventory table yet).
STOCK: dict[str, int] = {
    "wool beanie": 12,
    "mechanical keyboard": 0,
    "usb-c cable": 140,
    "winter jacket": 3,
    "bluetooth speaker": 0,
    "coffee maker": 7,
}


def check_stock(ctx: ToolContext, args: StockArgs) -> ToolResult:
    """How many units of a product are in stock."""
    name = args.product_name.strip().lower()
    if name not in STOCK:
        return {"error": f"Unknown product: {name}", "known_products": sorted(STOCK)}
    else:
        qty = STOCK[name]
        return {"product": name, "in_stock": qty > 0, "quantity": qty}


def change_delivery_address(ctx: ToolContext, args: AddressArgs) -> ToolResult:
    """Change where an order will be delivered. Business rules live in OrderService."""
    new = Address(street=args.street, postal_code=args.postal_code, city=args.city)
    try:
        changed = ctx.service.change_shipping_address(args.order_id, ctx.viewer, new)
    except OrderNotFoundError:
        return NOT_FOUND
    except AddressChangeNotAllowedError as exc:
        return {
            "error": (
                "The delivery address can no longer be changed: the parcel is already at "
                "the Posti pickup point or delivered."
            ),
            "status": exc.status,
        }
    return {
        "order_id": args.order_id.upper(),
        "changed": changed,
        "new_address": f"{new.street}, {new.postal_code} {new.city}",
    }


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args_model: type[ToolArgs]
    func: Callable[[ToolContext, Any], ToolResult]
    # Write tools: a function that describes the change for the customer to confirm.
    # None means a read-only tool that runs without asking.
    confirm_text: Callable[[Any], str] | None = None

    def schema(self) -> ChatCompletionToolParam:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.args_model.model_json_schema(),
            },
        }


TOOL_LIST = [
    Tool(
        name="get_order",
        description=(
            "Look up one of the customer's orders: status, warehouse, items, total and "
            "dates. Use it when the customer asks where an order is or what it contains."
        ),
        args_model=OrderIdArgs,
        func=get_order,
    ),
    Tool(
        name="check_return_eligibility",
        description=(
            "Check whether an order can still be returned (14-day window from delivery). "
            "Use it when the customer wants to return an order "
            "or asks if a return is still possible."
        ),
        args_model=OrderIdArgs,
        func=check_return_eligibility,
    ),
    Tool(
        name="check_stock",
        description=(
            "Check whether a product is in stock and how many units are left. "
            "Use it when the customer asks about availability."
        ),
        args_model=StockArgs,
        func=check_stock,
    ),
    Tool(
        name="change_delivery_address",
        description=(
            "Change the delivery address of one of the customer's orders. Only possible before "
            "the parcel reaches the Posti pickup point. Call it only when the customer has given "
            "the full new address (street, postal code and city)."
        ),
        args_model=AddressArgs,
        func=change_delivery_address,
        confirm_text=lambda a: (
            f"Change the delivery address of order {a.order_id.upper()} to "
            f"{a.street}, {a.postal_code} {a.city}."
        ),
    ),
]
TOOLS: dict[str, Tool] = {tool.name: tool for tool in TOOL_LIST}
TOOL_SCHEMAS: list[ChatCompletionToolParam] = [tool.schema() for tool in TOOL_LIST]
