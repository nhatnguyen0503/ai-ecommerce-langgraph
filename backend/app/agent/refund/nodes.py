"""Graph nodes. The LLM only reads the intent and writes the reply; every decision is code."""

import logging
from typing import Literal

from langchain_core.messages import AIMessage
from langgraph.runtime import Runtime
from langgraph.types import interrupt

from app.agent.refund.context import REPLY_LANGUAGES, GraphContext, Intent
from app.agent.refund.state import PER_TURN_FIELDS, AgentState, OrderFacts
from app.services.order_service import (
    CANCEL_BY_INTERCEPT_STATUSES,
    CANCEL_NOW_STATUSES,
    OrderCannotBeCancelledError,
    OrderNotFoundError,
)

logger = logging.getLogger(__name__)

CANCELLABLE_STATUSES = CANCEL_NOW_STATUSES | CANCEL_BY_INTERCEPT_STATUSES
PREFERENCES_KEY = "preferences"


def memory_namespace(user_id: int) -> tuple[str, ...]:
    """Where one customer's memory lives. The id comes from the JWT, never from the LLM."""
    return ("users", str(user_id))


def _remember(intent: Intent, runtime: Runtime[GraphContext]) -> str | None:
    """Save or forget the reply language. Returns what changed, if anything."""
    store = runtime.store
    if store is None:  # a graph built without a store (e.g. some tests)
        return None
    user_id = runtime.context.viewer.id
    if intent.forget_preferences:
        store.delete(memory_namespace(user_id), PREFERENCES_KEY)
        logger.info("preferences forgotten: user_id=%s", user_id)
        return "forgotten"
    if intent.preferred_language:
        store.put(
            memory_namespace(user_id), PREFERENCES_KEY, {"language": intent.preferred_language}
        )
        logger.info("preferences saved: user_id=%s", user_id)
        return "saved"
    return None


def _remembered_facts(runtime: Runtime[GraphContext]) -> list[str]:
    store = runtime.store
    if store is None:
        return []
    item = store.get(memory_namespace(runtime.context.viewer.id), PREFERENCES_KEY)
    language = item.value.get("language") if item else None
    if language not in REPLY_LANGUAGES:  # only known values reach the prompt
        return []
    return [f"The customer asked for replies in {language}: reply in {language}."]


def extract_intent(state: AgentState, runtime: Runtime[GraphContext]) -> dict:
    intent = runtime.context.llm.extract_intent(state["messages"])
    update: dict = dict.fromkeys(PER_TURN_FIELDS)
    update["intent_kind"] = intent.kind
    if intent.order_id:
        update["order_id"] = intent.order_id.strip().upper()
    update["memory_update"] = _remember(intent, runtime)
    return update


def route_after_extract(state: AgentState) -> Literal["lookup_order", "respond"]:
    kind = state.get("intent_kind", "other")
    if kind == "product_question" or not state.get("order_id"):
        return "respond"
    # Any other request that names an order gets the order looked up (read only), so the
    # reply never says "not found" for an order the customer owns.
    return "lookup_order"


def lookup_order(state: AgentState, runtime: Runtime[GraphContext]) -> dict:
    ctx = runtime.context
    order_id = state["order_id"]
    assert order_id is not None, "routing only reaches this node with an order id"
    try:
        # Issue 1: ownership check. Someone else's order looks like a missing one.
        order = ctx.service.get_order_for(order_id, ctx.viewer)
    except OrderNotFoundError:
        return {"order": None}
    facts: OrderFacts = {
        "id": order.id,
        "status": order.status,
        "total_amount": order.total_amount,
        "delivered_date": order.delivered_date.date().isoformat() if order.delivered_date else None,
    }
    return {"order": facts}


def route_after_lookup(
    state: AgentState,
) -> Literal["check_eligibility", "confirm_cancel", "respond"]:
    order = state.get("order")
    kind = state.get("intent_kind")
    if not order:
        return "respond"
    if kind == "return":
        return "check_eligibility"
    if kind == "cancel" and order["status"] in CANCELLABLE_STATUSES:
        return "confirm_cancel"
    return "respond"


def check_eligibility(state: AgentState, runtime: Runtime[GraphContext]) -> dict:
    ctx = runtime.context
    order_id = state["order_id"]
    assert order_id is not None, "routing only reaches this node with an order id"
    result = ctx.service.get_return_eligibility(order_id, viewer=ctx.viewer)
    return {"eligibility": result}


def route_after_eligibility(state: AgentState) -> Literal["approval_gate", "respond"]:
    eligibility = state.get("eligibility") or {}
    if not eligibility or not eligibility.get("eligible"):
        return "respond"
    return "approval_gate"


def approval_gate(state: AgentState, runtime: Runtime[GraphContext]) -> dict:
    """No side effects: decide only. Issue 4: the amount is the order total, nothing else."""
    amount = state["order"]["total_amount"]
    status = "auto_approved" if amount <= runtime.context.refund_ceiling_eur else "pending"
    return {"approval_status": status}


def route_after_approval_gate(state: AgentState) -> Literal["escalate_for_approval", "finalize"]:
    return "escalate_for_approval" if state["approval_status"] == "pending" else "finalize"


def escalate_for_approval(state: AgentState, runtime: Runtime[GraphContext]) -> dict:
    """Side effect in its OWN node: it finishes (and is checkpointed) before the pause,
    so the row is written once even though the next node is re-run on resume."""
    ctx = runtime.context
    order_id = state["order_id"]
    assert order_id is not None, "routing only reaches this node with an order id"
    request = ctx.service.open_return_request(
        order_id,
        ctx.viewer,
        reason="Return requested in chat",
        thread_id=ctx.thread_id,
        status="pending",
    )
    return {"return_request_id": request.id}


def wait_for_decision(state: AgentState) -> dict:
    """The pause point. Nothing before interrupt() may have side effects (it re-runs on resume).
    The admin API decides the request in the database BEFORE resuming (issue 6)."""
    decision = interrupt(
        {
            "type": "admin_approval",
            "return_request_id": state["return_request_id"],
            "order_id": state["order_id"],
            "amount_eur": state["order"]["total_amount"],
        }
    )
    return {"approval_status": "approved" if decision.get("approved") else "rejected"}


def confirm_cancel(state: AgentState) -> dict:
    """The customer must confirm. No side effects here: this node re-runs on resume."""
    order = state["order"]
    answer = interrupt(
        {
            "type": "customer_confirmation",
            "action": "cancel_order",
            "order_id": order["id"],
            "status": order["status"],
        }
    )
    return {"cancel_confirmed": bool(answer.get("confirmed"))}


def apply_cancellation(state: AgentState, runtime: Runtime[GraphContext]) -> dict:
    """Side effect in its own node, after the customer answered."""
    if not state.get("cancel_confirmed"):
        return {"cancel_result": None}  # the customer said no: change nothing

    ctx = runtime.context
    order_id = state["order_id"]
    assert order_id is not None, "routing only reaches this node with an order id"

    try:
        new_status = ctx.service.cancel_order(order_id, ctx.viewer)
    except OrderCannotBeCancelledError:
        # The order moved on while the customer was thinking (e.g. it was delivered).
        logger.info("cancel in chat refused order=%s", order_id)
        return {"cancel_result": None}

    logger.info("cancel in chat order=%s result=%s", order_id, new_status)
    return {"cancel_result": new_status}


def finalize(state: AgentState, runtime: Runtime[GraphContext]) -> dict:
    ctx = runtime.context
    order_id = state["order_id"]
    assert order_id is not None, "routing only reaches this node with an order id"
    status = state["approval_status"]
    assert status is not None
    amount = state["order"]["total_amount"]
    update: dict = {}

    request_id = state.get("return_request_id")
    if status == "auto_approved":
        # No row yet on this path (the pending path wrote it in escalate_for_approval,
        # and the admin API already stored the decision before resuming).
        request = ctx.service.open_return_request(
            order_id,
            ctx.viewer,
            reason="Return requested in chat",
            thread_id=ctx.thread_id,
            status="auto_approved",
        )
        request_id = request.id
        update["return_request_id"] = request_id

    if status in ("auto_approved", "approved"):
        assert request_id is not None, "an approved return always has a request row"
        update["return_tracking_code"] = ctx.service.create_return_label(request_id)
        note = (
            f"The return is approved. The refund of {amount:.2f} EUR is paid only after the "
            "parcel arrives at the warehouse; nothing has been paid yet."
        )
    else:
        note = f"The return of {amount:.2f} EUR was rejected by an admin."

    logger.info("refund finished order=%s status=%s", order_id, status)
    update["outcome_note"] = note
    return update


def _order_fact(order: OrderFacts) -> str:
    """Order facts as plain text, with the amount always shown with 2 decimals."""
    delivered = order["delivered_date"] or "not delivered yet"
    return (
        f"order: id={order['id']}, status={order['status']}, "
        f"total={order['total_amount']:.2f} EUR, delivered={delivered}"
    )


def respond(state: AgentState, runtime: Runtime[GraphContext]) -> dict:
    """Issue 5: the LLM gets only these facts, never the customer's name or email."""
    kind = state.get("intent_kind", "other")
    facts: list[str] = []
    if kind == "product_question":
        facts.append("Product questions are not supported yet: offer help with orders instead.")
    elif kind == "other" and not state.get("order_id"):
        if not state.get("memory_update"):
            facts.append("The request is unclear: ask how you can help with an order.")
    elif not state.get("order_id"):
        facts.append("No order id yet: ask for the order code, e.g. FI-10234.")
    elif not state.get("order"):
        facts.append(f"No order {state['order_id']} found for this customer.")
    else:
        if kind == "cancel" and state.get("cancel_confirmed") is False:
            # Only this fact: the order details made the LLM invent a reason.
            facts.append(
                f"The customer chose to keep order {state['order']['id']}: nothing was changed. "
                "Confirm in a friendly way that the order stays as it is. "
                "Do not say the request was declined or rejected, or that it cannot be cancelled."
            )
        else:
            facts.append(_order_fact(state["order"]))
            if kind == "cancel":
                result = state.get("cancel_result")
                if result == "cancelled":
                    facts.append("The order was cancelled and the full amount refunded.")
                elif result == "cancellation_requested":
                    facts.append(
                        "The cancellation is accepted. Posti was asked to stop the parcel; "
                        "the refund is paid when it is back at the warehouse."
                    )
                elif state["order"]["status"] in ("cancelled", "cancellation_requested"):
                    facts.append("This order is already cancelled or being cancelled.")
                else:
                    facts.append("Delivered orders cannot be cancelled; offer a return instead.")

    if state.get("eligibility"):
        facts.append(f"eligibility={state['eligibility']}")
    if state.get("approval_status") == "pending":
        facts.append(
            "The return is NOT approved yet: it was sent to a human for review. "
            "Do not say it is approved. The decision will appear in this chat, so the customer "
            "can come back and ask about the order. Do not promise an email or a notification."
        )
    elif state.get("outcome_note"):
        facts.append(f"outcome={state['outcome_note']}")
    if state.get("return_tracking_code"):
        facts.append(
            f"Return code {state['return_tracking_code']}: drop the parcel at any Posti point; "
            "the refund is paid when it arrives at the warehouse."
        )
    if state.get("memory_update") == "saved":
        facts.append("The reply language was saved for all future chats: confirm it briefly.")
    elif state.get("memory_update") == "forgotten":
        facts.append("The customer's saved preferences were deleted: confirm it briefly.")
    facts.extend(_remembered_facts(runtime))
    reply = runtime.context.llm.write_reply(state["messages"], "\n".join(facts))
    return {"messages": [AIMessage(content=reply)]}
