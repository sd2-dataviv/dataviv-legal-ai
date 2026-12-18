"""Contract register and deadlines: terms, expiry and notice dates, and every other date that matters.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-10
"""

from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _run_script(name: str) -> None:
    raw = op.get_bind().connection.dbapi_connection.driver_connection  # type: ignore[union-attr]
    await_only(raw.execute((SQL_DIR / name).read_text(encoding="utf-8")))


def upgrade() -> None:
    _run_script("0013_contracts.sql")


def downgrade() -> None:
    _run_script("0013_contracts_down.sql")
