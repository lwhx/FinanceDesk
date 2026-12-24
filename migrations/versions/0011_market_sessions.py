"""Preserve existing closing archives and classify their delivery history."""
from alembic import op
import sqlalchemy as sa

revision = "0011_market_sessions"
down_revision = "0010_reliable_reports"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("publish_logs", sa.Column("report_type", sa.String(32),
                  nullable=False, server_default="post_market"))
    op.create_index("ix_publish_session", "publish_logs", ["source", "is_test", "report_type", "id"])


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to preserve all market sessions")
