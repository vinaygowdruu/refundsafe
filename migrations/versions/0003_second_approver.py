"""A declined refund can be decided again, but only by a different approver."""

from pathlib import Path

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    # The plain cursor is used because "%" in the file is not a placeholder.
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(sql)


def downgrade() -> None:
    raise RuntimeError("Financial history is never removed. Restore a backup instead.")
