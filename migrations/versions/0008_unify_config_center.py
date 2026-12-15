"""Unify configuration center, admin users, and MCP token schema across main and feature branches."""
from pathlib import Path
from alembic import op
from backend.legacy_migration import migrate_to_unified_0008

revision = "0008_unify_config_center"
down_revision = "0007_mcp_tokens"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    db_file = Path(conn.engine.url.database).resolve() if conn.engine.url.database else None
    migrate_to_unified_0008(conn, db_file=db_file)


def downgrade():
    raise RuntimeError("Destructive downgrade disabled; restore pre-upgrade backup")
