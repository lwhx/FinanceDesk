"""Add the opt-in ChatGPT client and expiring OAuth credentials."""
from alembic import op
from sqlalchemy import Column, Integer, String, Text

revision = "0009_chatgpt_oauth"
down_revision = "0008_unify_config_center"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("oauth_clients",
        Column("client_id", String(64), primary_key=True),
        Column("issuer", Text, nullable=False),
        Column("redirect_uri", Text, nullable=False),
        Column("secret_hash", String(64), nullable=False))
    op.create_table("oauth_credentials",
        Column("digest", String(64), primary_key=True),
        Column("kind", String(12), nullable=False),
        Column("family", String(64), nullable=False, index=True),
        Column("expires", Integer, nullable=False, index=True),
        Column("scope", String(64), nullable=False),
        Column("challenge", String(43)),
        Column("state", Text))


def downgrade():
    op.drop_table("oauth_credentials")
    op.drop_table("oauth_clients")
