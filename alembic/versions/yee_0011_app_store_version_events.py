"""Record App Store Connect version transitions for this product."""

import sqlalchemy as sa
from alembic import op

revision = "yee_0011"
down_revision = "yee_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
	op.create_table(
		"app_store_version_events",
		sa.Column("event_id", sa.Uuid(), primary_key=True),
		sa.Column("version_id", sa.Uuid(), nullable=False),
		sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
		sa.Column("state", sa.String(64), nullable=False),
		sa.Column("version_label", sa.String(64), nullable=True),
	)


def downgrade() -> None:
	op.drop_table("app_store_version_events")
