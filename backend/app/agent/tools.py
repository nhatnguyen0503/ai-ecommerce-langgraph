"""Tools the support agent can call.

Each tool is a plain function: (ToolContext, **arguments from the LLM) -> JSON-serializable dict.
Arguments come from the LLM, so they are validated like user input. The current user comes
from the server-side session (ToolContext.viewer), never from the LLM.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from groq.types.chat import ChatCompletionToolParam

from app.models import User
from app.services.order_service import OrderNotFoundError, OrderService

ORDER_ID_PATTERN = re.compile(r"^[A-Za-z0-9-]{1,32}$")
NOT_FOUND = {"error": "Order not found!"}


@dataclass(frozen=True)
class ToolContext:
    service: OrderService
    viewer: User


ToolResult = dict[str, Any]


def get_order(ctx: ToolContext, order_id: str) -> ToolResult:
    """Status, Items and dates of one order the viewer may see."""
    if not ORDER_ID_PATTERN.fullmatch(order_id.strip()):
        return {"error": "Invalid order id format. Example: FI-10234."}
    try:
        order = ctx.service.get_order_for(order_id, ctx.viewer)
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
        "delivered_date": order.delivered_date.isoformat() if order.delivered_date else None,
        # no customer name / email: the LLM does not need personal data
    }


def check_return_eligibility(ctx: ToolContext, order_id: str) -> ToolResult:
    """Is the order inside the return window? Decided in code, not by the LLM."""
    if not ORDER_ID_PATTERN.fullmatch(order_id.strip()):
        return {"error": "Invalid order id format. Example: FI-10234."}
    try:
        result = ctx.service.get_return_eligibility(order_id, viewer=ctx.viewer)
    except OrderNotFoundError:
        return NOT_FOUND
    return {
        "order_id": order_id.strip().upper(),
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
MAX_PRODUCT_NAME_LENGTH = 100


def check_stock(ctx: ToolContext, product_name: str) -> ToolResult:
    """How many units of a product are in stock."""
    name = product_name.strip().lower()
    if not name or len(name) > MAX_PRODUCT_NAME_LENGTH:
        return {"error": "Invalid product name."}
    if name not in STOCK:
        return {"error": f"Unknown product: {name}", "known_products": sorted(STOCK)}
    else:
        qty = STOCK[name]
        return {"product": name, "in_stock": qty > 0, "quantity": qty}


TOOLS: dict[str, Callable[..., ToolResult]] = {
    "get_order": get_order,
    "check_return_eligibility": check_return_eligibility,
    "check_stock": check_stock,
}

TOOL_SCHEMAS: list[ChatCompletionToolParam] = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": (
                "Look up one of the customer's orders: status, warehouse, items, total and "
                "dates. Use it when the customer asks where an order is or what it contains."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {
                        "type": "string",
                        "description": "Order id such as FI-10234.",
                    }
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_return_eligibility",
            "description": (
                "Check whether an order can still be returned (14-day window from delivery). "
                "Use it when the customer wants to return an order "
                "or asks if a return is still possible."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {
                        "type": "string",
                        "description": "Order id such as FI-10234.",
                    }
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_stock",
            "description": (
                "Check whether a product is in stock and how many units are left. "
                "Use it when the customer asks about availability."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "product_name": {
                        "type": "string",
                        "description": "Product name, for example Wool Beanie.",
                    }
                },
                "required": ["product_name"],
            },
        },
    },
]
