"""Classify legacy test versions without modifying the archived payloads."""
from alembic import op
import sqlalchemy as sa

revision = "0010_reliable_reports"
down_revision = "0009_chatgpt_oauth"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("oauth_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("occurred_at", sa.Integer, nullable=False),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("grant_ref", sa.String(16)),
        sa.Column("error_code", sa.String(64)),
        sa.Column("expires", sa.Integer))
    op.create_table("legacy_tests",
        sa.Column("trade_date", sa.String(10), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True))
    op.add_column("publish_logs", sa.Column("is_test", sa.Integer, nullable=False, server_default="0"))
    op.execute("""
        INSERT INTO legacy_tests (trade_date, version)
        SELECT trade_date, version FROM report_versions
          WHERE report_type='daily_market'
            AND json_type(payload,'$.market_summary.is_test')='true'
    """)
    op.execute("""
        UPDATE publish_logs SET is_test=1
         WHERE status IN ('created','duplicate','updated')
           AND (trade_date,version) IN (SELECT trade_date,version FROM legacy_tests)
    """)


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to preserve separate archives")
