"""Verified calendar and daily price supplements, independent of immutable reports."""
from alembic import op
import sqlalchemy as sa

revision = "0013_market_data"
down_revision = "0012_mcp_portfolio"
branch_labels = None
depends_on = None


def upgrade():
    def provenance():
        return [sa.Column("provider", sa.String(120), nullable=False),
                sa.Column("tool", sa.String(120), nullable=False),
                sa.Column("acquired_at", sa.String(40), nullable=False),
                sa.Column("actor", sa.String(40), nullable=False)]

    op.create_table("calendar_sources", sa.Column("trade_date", sa.String(10), primary_key=True),
                    *provenance())
    op.create_table("market_daily",
        sa.Column("market", sa.String(2), primary_key=True),
        sa.Column("code", sa.String(6), primary_key=True),
        sa.Column("trade_date", sa.String(10), primary_key=True),
        sa.Column("open", sa.String(24)), sa.Column("high", sa.String(24)),
        sa.Column("low", sa.String(24)), sa.Column("close", sa.String(24), nullable=False),
        sa.Column("volume", sa.Integer), *provenance())
    op.create_index("ix_market_daily_date", "market_daily", ["trade_date"])


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to preserve market data")
