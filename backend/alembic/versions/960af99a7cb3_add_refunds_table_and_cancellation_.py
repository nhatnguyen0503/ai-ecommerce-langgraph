"""add refunds table and cancellation statuses

Revision ID: 960af99a7cb3
Revises: 3b77b4c71680
Create Date: 2026-12-19 13:20:20.716475

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "960af99a7cb3"
down_revision: Union[str, Sequence[str], None] = "3b77b4c71680"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "refunds",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.String(), nullable=False),
        sa.Column("amount_eur", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("reason IN ('cancellation', 'return')", name="ck_refunds_reason"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name="fk_refunds_order_id_orders"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id", name="uq_refunds_order_id"),
    )
    with op.batch_alter_table("orders") as batch_op:
        batch_op.create_check_constraint(
            "ck_orders_status",
            "status IN ('processing', 'in_transit', 'ready_for_pickup', 'delivered', "
            "'cancellation_requested', 'cancelled', 'returned')",
        )

    with op.batch_alter_table("order_events") as batch_op:
        batch_op.drop_constraint("ck_order_events_event_type", type_="check")
        batch_op.create_check_constraint(
            "ck_order_events_event_type",
            "event_type IN ('address_changed', 'cancelled', 'cancellation_requested', "
            "'intercept_failed', 'return_label_created', 'return_received', 'refund_issued')",
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("order_events") as batch_op:
        batch_op.drop_constraint("ck_order_events_event_type", type_="check")
        batch_op.create_check_constraint(
            "ck_order_events_event_type", "event_type IN ('address_changed')"
        )

    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_constraint("ck_orders_status", type_="check")

    op.drop_table("refunds")
