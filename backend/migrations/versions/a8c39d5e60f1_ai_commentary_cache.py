"""Add cached AI commentary and claim metadata.

Revision ID: a8c39d5e60f1
Revises: 2df48d8e55a3
Create Date: 2026-12-26 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a8c39d5e60f1"
down_revision: Union[str, Sequence[str], None] = "2df48d8e55a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "matches",
        sa.Column("last_commentary_seq", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "balls",
        sa.Column("template_commentary", sa.String(length=240), nullable=True),
    )
    op.add_column(
        "balls",
        sa.Column("ai_commentary", sa.String(length=240), nullable=True),
    )
    op.add_column(
        "balls",
        sa.Column("ai_commentary_seq", sa.Integer(), nullable=True),
    )
    op.add_column(
        "balls",
        sa.Column("commentary_claim_token", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "balls",
        sa.Column("commentary_claimed_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "balls",
        sa.Column("commentary_retry_after", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("balls", "commentary_retry_after")
    op.drop_column("balls", "commentary_claimed_until")
    op.drop_column("balls", "commentary_claim_token")
    op.drop_column("balls", "ai_commentary_seq")
    op.drop_column("balls", "ai_commentary")
    op.drop_column("balls", "template_commentary")
    op.drop_column("matches", "last_commentary_seq")
