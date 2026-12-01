"""Persist the developer cockpit's active model selection."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "control_model_configs",
        sa.Column("project_key", sa.String(64), primary_key=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model", sa.String(160)),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "provider IN ('environment', 'deterministic_fixture', 'ollama', 'deepseek', 'longcat')",
            name="ck_control_model_config_provider",
        ),
        sa.CheckConstraint("version >= 1", name="ck_control_model_config_version"),
    )


def downgrade() -> None:
    op.drop_table("control_model_configs")
