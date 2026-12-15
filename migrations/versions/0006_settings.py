"""Encrypted durable system configuration."""
from alembic import op
import sqlalchemy as sa

revision = "0006_settings"
down_revision = "0005_monitoring"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("system_settings",
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Integer(), nullable=False))


def downgrade():
    raise RuntimeError("Destructive downgrade disabled; restore pre-upgrade backup")
