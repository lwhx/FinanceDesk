"""Keep field-level provenance while preserving historical last-writer metadata."""
from alembic import op
import sqlalchemy as sa

revision = "0016_market_provenance"
down_revision = "0015_publication_center"
branch_labels = None
depends_on = None


def upgrade():
    # Old rows can only attest the last writer, not the origin of each value.
    # Leave them NULL and explicitly identify these as legacy on read.
    op.add_column("market_daily", sa.Column("field_sources", sa.Text()))


def downgrade():
    raise RuntimeError("Restore a matching pre-upgrade backup to preserve quote provenance")
