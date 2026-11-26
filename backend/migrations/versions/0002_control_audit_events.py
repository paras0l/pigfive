"""Persist administrative actions and their effects."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "control_audit_events",
        sa.Column("audit_event_id", sa.String(128), primary_key=True),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target_id", sa.String(160), nullable=False),
        sa.Column("affected_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("affected_count >= 0", name="ck_control_audit_events_affected_count"),
    )
    op.create_index(
        "ix_control_audit_events_created", "control_audit_events", ["created_at", "audit_event_id"]
    )


def downgrade() -> None:
    op.drop_table("control_audit_events")
