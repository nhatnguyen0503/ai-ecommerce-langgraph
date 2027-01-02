"""Put the demo data back to its starting state, with fresh dates.

Deletes the demo orders and everything attached to them (returns, refunds, events), the
demo users' chats and their LangGraph checkpoints, then seeds the demo orders again.
Demo users and their passwords stay. Other orders and users are not touched.

Run from backend/, with DATABASE_URL pointing at the database to reset:

    uv run python -m app.reset_demo          # dry run: prints what would be deleted
    uv run python -m app.reset_demo --yes    # delete and reseed
"""

import argparse
import sys
from typing import Any, cast

from sqlalchemy import CursorResult, Executable, delete, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.agent.refund.nodes import memory_namespace
from app.config import get_settings
from app.database import SessionLocal
from app.models import ChatThread, Order, OrderEvent, Refund, ReturnRequest, User
from app.seed import ADMIN_EMAIL, SAMPLE_ORDERS, seed

DEMO_ORDER_IDS = [o["id"] for o in SAMPLE_ORDERS]
DEMO_EMAILS = sorted({ADMIN_EMAIL} | {o["customer_email"] for o in SAMPLE_ORDERS})
# Created by LangGraph's PostgresSaver.setup(); not SQLAlchemy models.
CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")
# Created by LangGraph's PostgresStore.setup(): long-term memory, one namespace per user.
STORE_TABLE = "store"


def _rows(db: Session, statement: Executable, params: dict[str, Any] | None = None) -> int:
    """Run a DELETE and return how many rows it removed."""
    # execute() is typed as a generic Result; for DELETE it is a CursorResult with rowcount.
    result = cast(CursorResult[Any], db.execute(statement, params))
    return result.rowcount


def reset_demo(db: Session, *, apply: bool) -> dict[str, int]:
    """Delete demo activity and demo orders, then reseed them. Returns rows deleted per table.

    With apply=False everything runs inside the transaction and is rolled back (dry run).
    """
    user_ids = list(db.scalars(select(User.id).where(User.email.in_(DEMO_EMAILS))))
    thread_ids = list(db.scalars(select(ChatThread.id).where(ChatThread.user_id.in_(user_ids))))
    counts: dict[str, int] = {}

    # Checkpoints live in the same database only with Postgres (SQLite uses another file).
    existing_tables = set(inspect(db.get_bind()).get_table_names())
    for table in CHECKPOINT_TABLES:
        if table in existing_tables and thread_ids:
            # The table name comes from the constant above, never from user input.
            counts[table] = _rows(
                db, text(f"delete from {table} where thread_id = any(:ids)"), {"ids": thread_ids}
            )

    if STORE_TABLE in existing_tables and user_ids:
        # The store saves a namespace as its parts joined with dots, e.g. "users.4".
        prefixes = [".".join(memory_namespace(user_id)) for user_id in user_ids]
        counts[STORE_TABLE] = _rows(
            db, text("delete from store where prefix = any(:prefixes)"), {"prefixes": prefixes}
        )
    # Children before parents, because of the foreign keys.
    counts["chat_threads"] = _rows(db, delete(ChatThread).where(ChatThread.user_id.in_(user_ids)))
    for model in (Refund, ReturnRequest, OrderEvent):
        counts[model.__tablename__] = _rows(
            db, delete(model).where(model.order_id.in_(DEMO_ORDER_IDS))
        )
    counts["orders"] = _rows(db, delete(Order).where(Order.id.in_(DEMO_ORDER_IDS)))

    if apply:
        db.commit()
        seed(db)  # recreates the demo orders with fresh dates, linked to the demo users
    else:
        db.rollback()
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Reset the demo data to its starting state.")
    parser.add_argument("--yes", action="store_true", help="really delete and reseed")
    args = parser.parse_args()

    host = make_url(get_settings().database_url).host or "local file"
    print(f"Database host: {host}")
    with SessionLocal() as db:
        counts = reset_demo(db, apply=args.yes)
    for table, rows in counts.items():
        print(f"{table}: {rows}")
    print("Done: demo data reset." if args.yes else "Dry run only, nothing changed. Add --yes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
