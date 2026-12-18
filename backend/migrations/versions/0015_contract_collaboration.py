"""Contract collaboration: shares, saved views, clause library, reminder sends.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-18
"""

from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _run_script(name: str) -> None:
    raw = op.get_bind().connection.dbapi_connection.driver_connection  # type: ignore[union-attr]
    await_only(raw.execute((SQL_DIR / name).read_text(encoding="utf-8")))


def upgrade() -> None:
    _run_script("0015_contract_collaboration.sql")


def downgrade() -> None:
    _run_script("0015_contract_collaboration_down.sql")
