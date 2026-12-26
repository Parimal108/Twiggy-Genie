"""Allow user-issued revocable MCP tokens ('mcp') with optional label on auth_tokens.

Revision ID: 0004_auth_token_mcp_type
Revises: 0003_conv_pending_switch
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_auth_token_mcp_type"
down_revision: str | None = "0003_conv_pending_switch"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_auth_tokens_type", "auth_tokens", type_="check")
    op.create_check_constraint(
        "ck_auth_tokens_type",
        "auth_tokens",
        "token_type IN ('session','eval','mcp')",
    )
    op.add_column("auth_tokens", sa.Column("label", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_auth_tokens_label_len",
        "auth_tokens",
        "label IS NULL OR length(label) <= 60",
    )


def downgrade() -> None:
    op.drop_constraint("ck_auth_tokens_label_len", "auth_tokens", type_="check")
    op.drop_column("auth_tokens", "label")
    op.execute(sa.text("DELETE FROM auth_tokens WHERE token_type = 'mcp'"))
    op.drop_constraint("ck_auth_tokens_type", "auth_tokens", type_="check")
    op.create_check_constraint(
        "ck_auth_tokens_type",
        "auth_tokens",
        "token_type IN ('session','eval')",
    )
