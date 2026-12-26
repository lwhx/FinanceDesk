"""Track publication decisions and optionally schedule prevalidated local reports."""
import json
from datetime import date

from alembic import op
import sqlalchemy as sa

revision = "0015_publication_center"
down_revision = "0014_asset_types"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("scheduled_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("trade_date", sa.String(10), nullable=False),
        sa.Column("report_type", sa.String(32), nullable=False),
        sa.Column("run_at", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("payload", sa.Text()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(64)),
        sa.Column("finished_at", sa.Integer()),
        sa.Column("version", sa.Integer()),
        sa.Column("result", sa.String(24)))
    op.create_index("uq_scheduled_slot", "scheduled_reports", ["trade_date", "report_type"],
                    unique=True, sqlite_where=sa.text("status IN ('pending','running')"))
    op.create_index("ix_scheduled_due", "scheduled_reports", ["status", "next_attempt"])
    decisions = op.create_table("publication_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("trade_date", sa.String(10), nullable=False),
        sa.Column("report_type", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(24), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("batch_id", sa.Integer()))
    op.create_index("ix_publication_delivery", "publication_deliveries", ["trade_date", "report_type", "version"])
    op.create_index("uq_publication_batch", "publication_deliveries", ["batch_id"], unique=True)
    # v1.0.2 stored a small JSON reference. Never copy a secret, invent a skip reason or replay a batch.
    conn = op.get_bind()
    for row in conn.execute(sa.text(
            "SELECT id,created_at,message FROM notification_batches "
            "WHERE kind='report' AND channel='serverchan' ORDER BY id")):
        try:
            item = json.loads(row.message)
            day, kind, v = item["trade_date"], item["report_type"], item["version"]
            if (date.fromisoformat(day).isoformat() != day
                    or kind not in ("pre_market", "intraday", "post_market")
                    or type(v) is not int or not 0 < v <= 2147483647):
                continue
        except (ValueError, TypeError, KeyError, RecursionError):
            continue
        conn.execute(sa.insert(decisions).values(trade_date=day, report_type=kind, version=v,
                     batch_id=row.id, created_at=row.created_at, decision="queued"))


def downgrade():
    raise RuntimeError("Restore the matching pre-upgrade backup and image to preserve scheduled reports")
