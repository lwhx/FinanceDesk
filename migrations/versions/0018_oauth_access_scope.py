"""Keep the effective permissions of the last authenticated MCP request."""
from alembic import op
import sqlalchemy as sa

revision = "0018_oauth_access_scope"
down_revision = "0017_market_tasks"
branch_labels = None
depends_on = None


def upgrade():
    # Keep pre-upgrade events as unknown. Grant defaults are not evidence of usage.
    op.add_column("oauth_events", sa.Column("access_scope", sa.String(256)))


def downgrade():
    raise RuntimeError("Restore a matching pre-upgrade backup to preserve access diagnostics")
