"""Admin and audit: audit hash covers the time, closed matters, who may sit on a matter.

Revision ID: 0019
Revises: 0018 (re-chained by the lead when 0016-0018 land)
Create Date: 2026-12-19
"""

from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _run_script(name: str) -> None:
    raw = op.get_bind().connection.dbapi_connection.driver_connection  # type: ignore[union-attr]
    await_only(raw.execute((SQL_DIR / name).read_text(encoding="utf-8")))


def upgrade() -> None:
    _run_script("0019_admin_and_audit.sql")


def downgrade() -> None:
    _run_script("0019_admin_and_audit_down.sql")
