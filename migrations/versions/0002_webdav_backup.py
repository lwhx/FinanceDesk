"""Track WebDAV backup attempts."""
from alembic import op
import sqlalchemy as sa

revision = "0002_webdav_backup"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("backup_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("backup_day", sa.String(10), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("started_at", sa.Integer(), nullable=False),
        sa.Column("finished_at", sa.Integer()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("filename", sa.String(128)),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column("sha256", sa.String(64)),
        sa.Column("error_code", sa.String(64)),
        sa.Column("warning_code", sa.String(64)))
    op.create_index("ix_backup_day", "backup_runs", ["backup_day","trigger","started_at"])

def downgrade():
    raise RuntimeError("Destructive downgrade disabled; restore a pre-upgrade backup")
