from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3b77b4c71680"
down_revision: str | Sequence[str] | None = "59c3a65672f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("return_requests") as batch_op:
        batch_op.add_column(sa.Column("thread_id", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("decided_by_user_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_return_requests_thread_id", ["thread_id"])
        batch_op.create_foreign_key(
            "fk_return_requests_decided_by_user_id_users", "users", ["decided_by_user_id"], ["id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("return_requests") as batch_op:
        batch_op.drop_constraint("fk_return_requests_decided_by_user_id_users", type_="foreignkey")
        batch_op.drop_index("ix_return_requests_thread_id")
        batch_op.drop_column("decided_at")
        batch_op.drop_column("decided_by_user_id")
        batch_op.drop_column("thread_id")
