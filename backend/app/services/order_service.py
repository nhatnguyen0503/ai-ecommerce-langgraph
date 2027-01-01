import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal

from app.agent.business import check_return_eligibility
from app.clock import utc_now_naive
from app.integrations.posti import FakePostiClient, PostiClient
from app.models import Order, OrderEvent, Refund, ReturnRequest, User
from app.repositories.order_repository import OrderRepository

logger = logging.getLogger(__name__)

# Cancelling: refund at once before shipping; once moving, Posti must bring the parcel back first.
CANCEL_NOW_STATUSES = {"processing"}
CANCEL_BY_INTERCEPT_STATUSES = {"in_transit", "ready_for_pickup"}
ALREADY_CANCELLING_STATUSES = {"cancellation_requested", "cancelled"}

# The parcel can still be redirected only before it reaches the Posti pickup point.
ADDRESS_CHANGEABLE_STATUSES = {"processing", "in_transit"}

# Only an approved return gets a Posti return label.
LABEL_ALLOWED_STATUSES = {"approved", "auto_approved"}


class AddressChangeNotAllowedError(Exception):
    """The order is too far in delivery for the address to change."""

    def __init__(self, order_id: str, status: str) -> None:
        super().__init__(f"Address of order {order_id} cannot change in status {status}")
        self.order_id = order_id
        self.status = status


class OrderCannotBeCancelledError(Exception):
    """Delivered or returned orders are returned, not cancelled."""

    def __init__(self, order_id: str, status: str) -> None:
        super().__init__(f"Order {order_id} cannot be cancelled in status {status}")
        self.order_id = order_id
        self.status = status


class ReturnRequestNotPendingError(Exception):
    """The request was already decided (or does not exist)."""


class ReturnLabelNotAllowedError(Exception):
    """The return is not approved (pending, rejected or unknown), so no label."""

    def __init__(self, request_id: int, status: str | None) -> None:
        super().__init__(f"Return request {request_id} cannot get a label in status {status}")
        self.request_id = request_id
        self.status = status


class ReturnNotAwaitedError(Exception):
    """Only a return with a Posti label (awaiting_return) can be received."""

    def __init__(self, request_id: int, status: str | None) -> None:
        super().__init__(f"Return request {request_id} cannot be received in status {status}")
        self.request_id = request_id
        self.status = status


@dataclass(frozen=True)
class Address:
    street: str
    postal_code: str
    city: str
    """"""


class OrderNotFoundError(Exception):
    """Raised when no order matches the given ID."""

    def __init__(self, order_id: str) -> None:
        super().__init__(f"Order {order_id} not found")
        self.order_id = order_id


class OrderService:
    def __init__(
        self, repo: OrderRepository, window_days: int, posti: PostiClient | None = None
    ) -> None:
        self.repo = repo
        self.window_days = window_days
        self.posti = posti or FakePostiClient()

    def list_orders(self) -> list[Order]:
        """List all orders"""
        return list(self.repo.list_all())

    def get_order(self, order_id: str) -> Order:
        normalized_id = order_id.upper().strip()
        logger.debug("Debug %s", normalized_id)
        order = self.repo.get_by_id(normalized_id)
        if order is None:
            logger.info("Order not found: %s", normalized_id)
            raise OrderNotFoundError(normalized_id)
        return order

    def get_order_for(self, order_id: str, viewer: User) -> Order:
        """Like get_order, but customers may only see their own orders.

        Someone else's order raises the SAME OrderNotFoundError as a missing one,
        so order ids cannot be probed.
        """
        order = self.get_order(order_id)
        if viewer.role != "admin" and order.user_id != viewer.id:
            logger.info("Order %s hidden from user_id=%s", order.id, viewer.id)
            raise OrderNotFoundError(order.id)
        return order

    def get_return_eligibility(
        self, order_id: str, now: datetime | None = None, viewer: User | None = None
    ) -> dict:
        order = self.get_order_for(order_id, viewer) if viewer else self.get_order(order_id)
        if self.repo.has_open_return_request(order.id):
            # One open return per order: asking again must not create a second label.
            return {
                "eligible": False,
                "days_since_delivery": None,
                "reason": "A return is already open for this order.",
            }
        result = check_return_eligibility(
            {
                "id": order.id,
                "status": order.status,
                "delivered_date": order.delivered_date.isoformat()
                if order.delivered_date
                else None,
            },
            now=now,
            window_days=self.window_days,
        )

        logger.info(
            "Return eligibility for %s: eligible=%s, days_since_delivery=%s",
            order.id,
            result["eligible"],
            result["days_since_delivery"],
        )
        return result

    def change_shipping_address(self, order_id: str, viewer: User, new: Address) -> bool:
        """Change the delivery address and record it in order_events, in one transaction.

        Returns True if the address changed, False if it already was `new` (idempotent).
        """
        order = self.get_order_for(order_id, viewer)  # ownership: someone else's -> not found
        if order.status not in ADDRESS_CHANGEABLE_STATUSES:
            raise AddressChangeNotAllowedError(order.id, order.status)

        old = _address_of(order)
        if old == new:
            return False  # nothing to do, no audit row

        order.shipping_street = new.street
        order.shipping_postal_code = new.postal_code
        order.shipping_city = new.city
        self.repo.add_event(
            OrderEvent(
                order_id=order.id,
                event_type="address_changed",
                actor_user_id=viewer.id,
                details={"old": asdict(old) if old else None, "new": asdict(new)},
            )
        )
        self.repo.commit()  # the new address and the audit row are saved together
        logger.info("Shipping address changed: order=%s user_id=%s", order.id, viewer.id)
        return True

    def open_return_request(
        self, order_id: str, viewer: User, reason: str, thread_id: str, status: str
    ) -> ReturnRequest:
        """Record a refund request for the FULL order total.

        The amount always comes from the order, never from the customer or the LLM.
        """
        order = self.get_order_for(order_id, viewer)  # ownership: someone else's -> not found
        request = ReturnRequest(
            order_id=order.id,
            reason=reason,
            amount_eur=Decimal(str(order.total_amount)),
            status=status,  # "pending" or "auto_approved"
            thread_id=thread_id,
        )
        self.repo.add_return_request(request)
        self.repo.commit()
        return request

    def decide_return_request(self, request_id: int, admin: User, approved: bool) -> None:
        """Approve or reject a pending request exactly once, even under concurrent clicks."""
        changed = self.repo.decide_if_pending(
            request_id,
            status="approved" if approved else "rejected",
            admin_id=admin.id,
            decided_at=utc_now_naive(),
        )
        if not changed:
            raise ReturnRequestNotPendingError(str(request_id))
        self.repo.commit()

    def cancel_order(self, order_id: str, viewer: User) -> str:
        """Cancel by status. Returns the new status. Calling it twice changes nothing."""
        order = self.get_order_for(order_id, viewer)  # ownership: someone else's -> not found

        if order.status in ALREADY_CANCELLING_STATUSES:
            return order.status  # idempotent: no new rows

        previous = order.status
        if previous in CANCEL_NOW_STATUSES:
            order.status = "cancelled"
            self._issue_refund(order, "cancellation", viewer.id)
            self._add_status_event(order, "cancelled", viewer.id, {"from": previous})
        elif previous in CANCEL_BY_INTERCEPT_STATUSES:
            order.status = "cancellation_requested"
            self._add_status_event(
                order,
                "cancellation_requested",
                viewer.id,
                {"from": previous, "posti": "intercept_requested"},
            )
        else:
            raise OrderCannotBeCancelledError(order.id, order.status)

        self.repo.commit()  # status, refund and events are saved together
        logger.info(
            "Order cancel: order=%s status=%s user_id=%s", order.id, order.status, viewer.id
        )
        return order.status

    def confirm_parcel_returned(self, order_id: str, staff: User) -> Refund:
        """Warehouse staff: the intercepted parcel is back, so complete the cancellation."""
        order = self.get_order(order_id)  # staff are not the owner: no ownership check
        if order.status != "cancellation_requested":
            raise OrderCannotBeCancelledError(order.id, order.status)

        order.status = "cancelled"
        refund = self._issue_refund(order, "cancellation", staff.id)
        self._add_status_event(order, "cancelled", staff.id, {"from": "cancellation_requested"})

        self.repo.commit()
        logger.info("Parcel returned: order=%s refund_id=%s", order.id, refund.id)
        return refund

    def create_return_label(self, request_id: int) -> str:
        """Create the Posti return label once. Returns the tracking code."""
        request = self.repo.get_return_request(request_id)
        if request is None:
            raise ReturnLabelNotAllowedError(request_id, None)

        if request.return_tracking_code:
            return request.return_tracking_code  # layer 1: already done, Posti not called

        if request.status not in LABEL_ALLOWED_STATUSES:
            raise ReturnLabelNotAllowedError(request.id, request.status)

        # Layer 2: the same key always gives the same label, even if we retry after a crash.
        label = self.posti.create_return_label(request.order_id, f"return-request-{request.id}")

        request.return_tracking_code = label.tracking_code
        request.status = "awaiting_return"
        self.repo.add_event(
            OrderEvent(
                order_id=request.order_id,
                event_type="return_label_created",
                actor_user_id=None,  # the system, after an approval
                details={"return_request_id": request.id, "tracking_code": label.tracking_code},
            )
        )
        self.repo.commit()  # code, status and event are saved together
        logger.info("Return label created: request=%s order=%s", request.id, request.order_id)
        return label.tracking_code

    def receive_returned_parcel(self, request_id: int, staff: User) -> Refund:
        """Warehouse staff: the returned parcel arrived, so refund and close the return."""
        request = self.repo.get_return_request(request_id)
        if request is None:
            raise ReturnNotAwaitedError(request_id, None)

        order = self.get_order(request.order_id)
        if request.status == "refunded":
            refund = self.repo.get_refund_for_order(order.id)
            assert refund is not None, "a refunded return always has a refund row"
            return refund  # idempotent: scanning the parcel twice pays once

        if request.status != "awaiting_return":
            raise ReturnNotAwaitedError(request.id, request.status)

        request.status = "refunded"
        order.status = "returned"
        refund = self._issue_refund(order, "return", staff.id)
        self._add_status_event(
            order, "return_received", staff.id, {"return_request_id": request.id}
        )

        self.repo.commit()  # both statuses, the refund and the events are saved together
        logger.info("Return received: request=%s order=%s", request.id, order.id)
        return refund

    def _issue_refund(self, order: Order, reason: str, actor_id: int | None) -> Refund:
        """Refund the full order total once. Does not commit: the caller commits."""
        existing = self.repo.get_refund_for_order(order.id)
        if existing is not None:
            return existing  # idempotent: a second call never pays again
        refund = Refund(
            order_id=order.id,
            amount_eur=Decimal(str(order.total_amount)),
            reason=reason,
        )
        self.repo.add_refund(refund)
        self._add_status_event(
            order,
            "refund_issued",
            actor_id,
            {"amount_eur": str(refund.amount_eur), "reason": reason},
        )
        return refund

    def _add_status_event(
        self, order: Order, event_type: str, actor_id: int | None, details: dict
    ) -> None:
        """One audit row in order_events (saved with the caller's commit)."""
        self.repo.add_event(
            OrderEvent(
                order_id=order.id,
                event_type=event_type,
                actor_user_id=actor_id,
                details=details,
            )
        )

    def list_return_requests(self, status: str = "pending") -> list[ReturnRequest]:
        return list(self.repo.list_return_requests(status))


def _address_of(order: Order) -> Address | None:
    """The order's current address, or None for old orders without one."""
    if not (order.shipping_street and order.shipping_postal_code and order.shipping_city):
        return None
    return Address(
        street=order.shipping_street,
        postal_code=order.shipping_postal_code,
        city=order.shipping_city,
    )
