"""add return tracking code and return request statuses

Revision ID: fb5e54768c4d
Revises: 960af99a7cb3
Create Date: 2026-12-24 09:15:00.652955

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "fb5e54768c4d"
down_revision: Union[str, Sequence[str], None] = "960af99a7cb3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("return_requests") as batch_op:
        batch_op.add_column(sa.Column("return_tracking_code", sa.String(), nullable=True))
        batch_op.create_check_constraint(
            "ck_return_requests_status",
            "status IN ('pending', 'approved', 'rejected', 'auto_approved', "
            "'awaiting_return', 'refunded')",
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("return_requests") as batch_op:
        batch_op.drop_constraint("ck_return_requests_status", type_="check")
        batch_op.drop_column("return_tracking_code")
