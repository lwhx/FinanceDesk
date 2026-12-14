"""Persistent incidents and notification queue."""
from alembic import op
import sqlalchemy as sa
revision = "0005_monitoring"
down_revision = "0004_backtests"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("publish_logs",sa.Column("source",sa.String(16),nullable=False,server_default="unknown"))
    op.create_index("ix_publish_source_id","publish_logs",["source","id"])
    op.create_table("monitor_incidents",
        sa.Column("id",sa.Integer(),primary_key=True,autoincrement=True),
        sa.Column("incident_key",sa.String(100),nullable=False),sa.Column("kind",sa.String(40),nullable=False),
        sa.Column("subject",sa.String(40),nullable=False),sa.Column("message",sa.Text(),nullable=False),
        sa.Column("state",sa.String(16),nullable=False),sa.Column("first_seen",sa.Integer(),nullable=False),
        sa.Column("last_seen",sa.Integer(),nullable=False),sa.Column("finished_at",sa.Integer()))
    op.create_index("ix_monitor_incident_state","monitor_incidents",["state","incident_key"])
    op.create_table("notification_batches",
        sa.Column("id",sa.Integer(),primary_key=True,autoincrement=True),sa.Column("channel",sa.String(16),nullable=False),
        sa.Column("kind",sa.String(16),nullable=False),sa.Column("incident_ids",sa.Text(),nullable=False),
        sa.Column("message",sa.Text(),nullable=False),sa.Column("status",sa.String(16),nullable=False),
        sa.Column("created_at",sa.Integer(),nullable=False),sa.Column("next_attempt",sa.Integer(),nullable=False),
        sa.Column("attempts",sa.Integer(),nullable=False),sa.Column("last_error",sa.String(64)),
        sa.Column("finished_at",sa.Integer()))
    op.create_index("ix_notification_queue","notification_batches",["channel","status","next_attempt"])
    op.create_table("notification_attempts",
        sa.Column("id",sa.Integer(),primary_key=True,autoincrement=True),sa.Column("batch_id",sa.Integer(),nullable=False),
        sa.Column("channel",sa.String(16),nullable=False),sa.Column("attempted_at",sa.Integer(),nullable=False),
        sa.Column("status",sa.String(16),nullable=False),sa.Column("error_code",sa.String(64)),
        sa.ForeignKeyConstraint(["batch_id"],["notification_batches.id"]))
    op.create_index("ix_notification_daily","notification_attempts",["channel","attempted_at"])

def downgrade():
    raise RuntimeError("Destructive downgrade disabled; restore pre-upgrade backup")
