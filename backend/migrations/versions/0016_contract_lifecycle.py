"""Contract lifecycle: stage, type, owner, value, events, share expiry, questions.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-19
"""

from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _run_script(name: str) -> None:
    raw = op.get_bind().connection.dbapi_connection.driver_connection  # type: ignore[union-attr]
    await_only(raw.execute((SQL_DIR / name).read_text(encoding="utf-8")))


def upgrade() -> None:
    _run_script("0016_contract_lifecycle.sql")


def downgrade() -> None:
    _run_script("0016_contract_lifecycle_down.sql")
