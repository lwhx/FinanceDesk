"""Initial immutable report archive."""
from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("reports",sa.Column("trade_date",sa.String(10),primary_key=True),
        sa.Column("report_type",sa.String(32),primary_key=True),
        sa.Column("latest_version",sa.Integer(),nullable=False))
    op.create_table("report_versions",
        sa.Column("trade_date",sa.String(10),nullable=False),sa.Column("report_type",sa.String(32),nullable=False),
        sa.Column("version",sa.Integer(),nullable=False),sa.Column("content_hash",sa.String(64),nullable=False),
        sa.Column("generated_at",sa.String(40),nullable=False),sa.Column("saved_at",sa.String(40),nullable=False),
        sa.Column("payload",sa.Text(),nullable=False),
        sa.PrimaryKeyConstraint("trade_date","report_type","version"),
        sa.ForeignKeyConstraint(["trade_date","report_type"],["reports.trade_date","reports.report_type"]))
    op.create_index("uq_report_content","report_versions",["trade_date","report_type","content_hash"],unique=True)
    op.create_table("stock_refs",
        sa.Column("trade_date",sa.String(10),nullable=False),sa.Column("report_type",sa.String(32),nullable=False),
        sa.Column("version",sa.Integer(),nullable=False),sa.Column("section",sa.String(40),nullable=False),
        sa.Column("row_index",sa.Integer(),nullable=False),sa.Column("market",sa.String(2),nullable=False),
        sa.Column("code",sa.String(6),nullable=False),sa.Column("name",sa.String(150),nullable=False),
        sa.PrimaryKeyConstraint("trade_date","report_type","version","section","row_index"),
        sa.ForeignKeyConstraint(["trade_date","report_type","version"],
            ["report_versions.trade_date","report_versions.report_type","report_versions.version"]))
    op.create_index("ix_stock_symbol","stock_refs",["market","code","trade_date"])
    op.create_table("trading_calendar",sa.Column("trade_date",sa.String(10),primary_key=True),
                    sa.Column("is_open",sa.Integer(),nullable=False))
    op.create_table("sessions",sa.Column("token_hash",sa.String(64),primary_key=True),
                    sa.Column("expires_at",sa.Integer(),nullable=False))
    op.create_table("publish_logs",sa.Column("id",sa.Integer(),primary_key=True,autoincrement=True),
        sa.Column("saved_at",sa.String(40),nullable=False),sa.Column("trade_date",sa.String(10),nullable=False),
        sa.Column("status",sa.String(32),nullable=False),sa.Column("version",sa.Integer()),
        sa.Column("error_code",sa.String(64)))

def downgrade():
    raise RuntimeError("Destructive downgrade disabled; restore a pre-upgrade backup")
