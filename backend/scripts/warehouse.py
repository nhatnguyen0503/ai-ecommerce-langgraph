"""Warehouse staff: confirm that a parcel came back, which triggers the refund.

Run from backend/:

    uv run python -m scripts.warehouse parcel-back --order FI-10239 --staff-email admin@example.fi
    uv run python -m scripts.warehouse return-received --request 3 --staff-email admin@example.fi

Later this becomes buttons in the admin dashboard, calling the same service methods.
"""

import argparse
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.logging_config import setup_logging
from app.models import Refund, User
from app.repositories.order_repository import OrderRepository
from app.services.order_service import (
    OrderCannotBeCancelledError,
    OrderNotFoundError,
    OrderService,
    ReturnNotAwaitedError,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Warehouse actions that refund a customer.")
    sub = parser.add_subparsers(dest="command", required=True)

    back = sub.add_parser("parcel-back", help="An intercepted (cancelled) parcel is back.")
    back.add_argument("--order", required=True, help="order id, e.g. FI-10239")
    back.add_argument("--staff-email", required=True)

    received = sub.add_parser("return-received", help="A returned parcel arrived.")
    received.add_argument("--request", type=int, required=True, help="return request id")
    received.add_argument("--staff-email", required=True)
    return parser.parse_args()


def find_staff(db: Session, email: str) -> User:
    """Only admins may trigger refunds."""
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None or user.role != "admin":
        sys.exit("Only staff can do this.")
    return user


def main() -> None:
    args = parse_args()
    settings = get_settings()
    setup_logging(settings.log_level)

    with SessionLocal() as db:
        staff = find_staff(db, args.staff_email)
        service = OrderService(OrderRepository(db), window_days=settings.return_window_days)
        try:
            refund: Refund
            if args.command == "parcel-back":
                refund = service.confirm_parcel_returned(args.order, staff)
            else:
                refund = service.receive_returned_parcel(args.request, staff)
        except (OrderNotFoundError, OrderCannotBeCancelledError, ReturnNotAwaitedError) as error:
            sys.exit(f"Not done: {error}")

        print(f"Refunded {refund.amount_eur} EUR (refund {refund.id}, order {refund.order_id})")


if __name__ == "__main__":
    main()
