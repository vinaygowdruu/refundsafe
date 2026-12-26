"""When to check a movement again, saved so that a restart keeps the waiting times."""

from pathlib import Path

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    # The plain cursor is used because "%" in the file is not a placeholder.
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(sql)


def downgrade() -> None:
    raise RuntimeError("Financial history is never removed. Restore a backup instead.")
