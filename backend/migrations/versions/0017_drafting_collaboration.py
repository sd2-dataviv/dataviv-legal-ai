"""Drafting and collaboration: contract drafts, approvers and rules, guest links, notifications, live relay.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-19
"""

from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _run_script(name: str) -> None:
    raw = op.get_bind().connection.dbapi_connection.driver_connection  # type: ignore[union-attr]
    await_only(raw.execute((SQL_DIR / name).read_text(encoding="utf-8")))


def upgrade() -> None:
    _run_script("0017_drafting_collaboration.sql")


def downgrade() -> None:
    _run_script("0017_drafting_collaboration_down.sql")
