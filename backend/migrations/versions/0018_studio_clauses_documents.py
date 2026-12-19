"""Studio documents in matters, shares and saved versions; corrected document types.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-19
"""

from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _run_script(name: str) -> None:
    raw = op.get_bind().connection.dbapi_connection.driver_connection  # type: ignore[union-attr]
    await_only(raw.execute((SQL_DIR / name).read_text(encoding="utf-8")))


def upgrade() -> None:
    _run_script("0018_studio_clauses_documents.sql")


def downgrade() -> None:
    _run_script("0018_studio_clauses_documents_down.sql")
