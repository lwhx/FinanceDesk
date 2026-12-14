"""Immutable manual price datasets and reproducible backtests."""
from alembic import op
import sqlalchemy as sa
revision = "0004_backtests"
down_revision = "0003_trade_ledger"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("backtest_datasets",
        sa.Column("id",sa.String(64),primary_key=True),
        sa.Column("market",sa.String(2),nullable=False),sa.Column("code",sa.String(6),nullable=False),
        sa.Column("name",sa.String(150),nullable=False),sa.Column("source",sa.String(200),nullable=False),
        sa.Column("signal_basis",sa.String(24),nullable=False),
        sa.Column("start_date",sa.String(10),nullable=False),sa.Column("end_date",sa.String(10),nullable=False),
        sa.Column("bar_count",sa.Integer(),nullable=False),sa.Column("created_at",sa.String(40),nullable=False),
        sa.Column("payload",sa.Text(),nullable=False))
    op.create_table("backtest_runs",
        sa.Column("id",sa.String(64),primary_key=True),
        sa.Column("dataset_id",sa.String(64),nullable=False),sa.Column("strategy",sa.String(40),nullable=False),
        sa.Column("start_date",sa.String(10),nullable=False),sa.Column("end_date",sa.String(10),nullable=False),
        sa.Column("created_at",sa.String(40),nullable=False),sa.Column("payload",sa.Text(),nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"],["backtest_datasets.id"]))
    op.create_index("ix_backtest_runs_created","backtest_runs",["created_at"])

def downgrade():
    raise RuntimeError("Destructive downgrade disabled; restore a pre-upgrade backup")
