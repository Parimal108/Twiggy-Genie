"""Add pending restaurant-switch gate columns on conversations.

Revision ID: 0003_conv_pending_switch
Revises: 0002_conv_pending_cfm
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_conv_pending_switch"
down_revision: str | None = "0002_conv_pending_cfm"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("pending_switch_dish_id", sa.Text(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("pending_switch_quantity", sa.Integer(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("pending_switch_cart_version", sa.Integer(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("pending_switch_turn", sa.Integer(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "pending_switch_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_conv_pending_switch_qty",
        "conversations",
        "pending_switch_quantity IS NULL OR (pending_switch_quantity BETWEEN 1 AND 50)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_conv_pending_switch_qty", "conversations", type_="check")
    op.drop_column("conversations", "pending_switch_payload")
    op.drop_column("conversations", "pending_switch_turn")
    op.drop_column("conversations", "pending_switch_cart_version")
    op.drop_column("conversations", "pending_switch_quantity")
    op.drop_column("conversations", "pending_switch_dish_id")
