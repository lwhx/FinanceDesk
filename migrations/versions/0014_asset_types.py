"""Explicit instrument type and industry labels on manual ledger entries."""
from alembic import op
import sqlalchemy as sa

revision = "0014_asset_types"
down_revision = "0013_market_data"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("trades", sa.Column("asset_type", sa.String(12), nullable=False, server_default="stock"))
    op.add_column("trades", sa.Column("industry", sa.String(60), nullable=False, server_default=""))


def downgrade():
    raise RuntimeError("Restore a matching database and image to preserve asset labels")
