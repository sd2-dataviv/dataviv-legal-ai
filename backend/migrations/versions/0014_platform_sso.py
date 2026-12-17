"""Platform sign-in (SSO): users.platform_id and the platform_sign_in() lookup.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-16
"""

from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _run_script(name: str) -> None:
    raw = op.get_bind().connection.dbapi_connection.driver_connection  # type: ignore[union-attr]
    await_only(raw.execute((SQL_DIR / name).read_text(encoding="utf-8")))


def upgrade() -> None:
    _run_script("0014_platform_sso.sql")


def downgrade() -> None:
    _run_script("0014_platform_sso_down.sql")
