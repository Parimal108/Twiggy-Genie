"""Add encrypted pending confirmation slot on conversations for multi-turn Genie gate.

Revision ID: 0002_conv_pending_cfm
Revises: 0001_initial_schema
Create Date: 2026-12-25
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_conv_pending_cfm"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("pending_confirmation_enc", sa.Text(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "pending_requires_high_value",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("conversations", "pending_requires_high_value")
    op.drop_column("conversations", "pending_confirmation_enc")
