"""Persistent configuration center, admin users, and dynamic MCP tokens."""
from alembic import op
import sqlalchemy as sa

revision = "0006_settings_and_mcp_tokens"
down_revision = "0005_monitoring"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "admin_users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(100), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(256), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
    )
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("is_secret", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.String(40), nullable=False),
    )
    op.create_table(
        "mcp_tokens",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("token_prefix", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("last_used_at", sa.String(40), nullable=True),
        sa.Column("revoked_at", sa.String(40), nullable=True),
    )
    op.create_index("ix_mcp_tokens_status", "mcp_tokens", ["status", "id"])
    op.add_column("publish_logs", sa.Column("token_id", sa.Integer(), nullable=True))
    op.add_column("publish_logs", sa.Column("token_name", sa.String(100), nullable=True))


def downgrade():
    raise RuntimeError("Destructive downgrade disabled; restore pre-upgrade backup")
