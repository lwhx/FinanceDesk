"""Write-only MCP token registry and legacy bridge authorization."""
from alembic import op
import sqlalchemy as sa
revision = "0007_mcp_tokens"
down_revision = "0006_settings"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("mcp_tokens",
        sa.Column("id",sa.String(40),primary_key=True),
        sa.Column("name",sa.String(100),nullable=False),
        sa.Column("kind",sa.String(20),nullable=False),
        sa.Column("token_hash",sa.String(64),nullable=False,unique=True),
        sa.Column("created_at",sa.Integer(),nullable=False),
        sa.Column("expires_at",sa.Integer()),
        sa.Column("revoked_at",sa.Integer()),
        sa.Column("last_used_at",sa.Integer()))


def downgrade():
    raise RuntimeError("Destructive downgrade disabled; restore pre-upgrade backup")
