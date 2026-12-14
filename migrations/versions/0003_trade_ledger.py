"""Independent personal transaction ledger."""
from alembic import op
import sqlalchemy as sa

revision = "0003_trade_ledger"
down_revision = "0002_webdav_backup"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("trades",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("client_id", sa.String(36), nullable=False, unique=True),
        sa.Column("trade_date", sa.String(10), nullable=False),
        sa.Column("trade_time", sa.String(8), nullable=False),
        sa.Column("market", sa.String(2), nullable=False),
        sa.Column("code", sa.String(6), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_cny", sa.String(24), nullable=False),
        sa.Column("fee_cny", sa.String(24), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("voided_at", sa.String(40)),
        sa.Column("void_reason", sa.String(500)))
    op.create_index("ix_trades_symbol_order", "trades", ["market","code","trade_date","trade_time","id"])
    op.create_index("ix_trades_day_order", "trades", ["trade_date","trade_time","id"])

def downgrade():
    raise RuntimeError("Destructive downgrade disabled; restore pre-upgrade backup")
