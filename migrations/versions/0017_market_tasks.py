"""Persist only the scope of a historical quote repair task."""
from alembic import op
import sqlalchemy as sa

revision = "0017_market_tasks"
down_revision = "0016_market_provenance"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("market_tasks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("scope", sa.Text(), nullable=False, unique=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("archived", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    raise RuntimeError("Restore a matching pre-upgrade backup to preserve market tasks")
