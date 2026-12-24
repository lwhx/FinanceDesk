"""Keep old clients write-only and retain immutable position snapshots."""
from alembic import op
import sqlalchemy as sa

revision = "0012_mcp_portfolio"
down_revision = "0011_market_sessions"
branch_labels = None
depends_on = None


def upgrade():
    for table, field in (("mcp_tokens", "scopes"), ("oauth_clients", "default_scope")):
        op.add_column(table, sa.Column(field, sa.String(256), nullable=False,
                                      server_default="reports.write"))
    with op.batch_alter_table("oauth_credentials") as batch:
        batch.alter_column("scope", existing_type=sa.String(64), type_=sa.String(256), existing_nullable=False)
    op.create_table("portfolio_syncs",
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("as_of", sa.String(10), nullable=False),
        sa.Column("saved_at", sa.String(40), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(40), nullable=False),
        sa.Column("report_version", sa.Integer),
        sa.Column("positions", sa.Text, nullable=False),
        sa.Column("confirmation", sa.String(64), nullable=False, unique=True))


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to preserve holdings and scoped credentials")
