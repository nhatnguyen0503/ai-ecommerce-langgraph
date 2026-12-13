import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal

from app.agent.business import check_return_eligibility
from app.clock import utc_now_naive
from app.models import Order, OrderEvent, ReturnRequest, User
from app.repositories.order_repository import OrderRepository

logger = logging.getLogger(__name__)

# The parcel can still be redirected only before it reaches the Posti pickup point.
ADDRESS_CHANGEABLE_STATUSES = {"processing", "in_transit"}


class AddressChangeNotAllowedError(Exception):
    """The order is too far in delivery for the address to change."""

    def __init__(self, order_id: str, status: str) -> None:
        super().__init__(f"Address of order {order_id} cannot change in status {status}")
        self.order_id = order_id
        self.status = status


class ReturnRequestNotPendingError(Exception):
    """The request was already decided (or does not exist)."""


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
    def __init__(self, repo: OrderRepository, window_days: int) -> None:
        self.repo = repo
        self.window_days = window_days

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


def _address_of(order: Order) -> Address | None:
    """The order's current address, or None for old orders without one."""
    if not (order.shipping_street and order.shipping_postal_code and order.shipping_city):
        return None
    return Address(
        street=order.shipping_street,
        postal_code=order.shipping_postal_code,
        city=order.shipping_city,
    )
