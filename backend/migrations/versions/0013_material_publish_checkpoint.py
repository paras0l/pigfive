"""Queue checkpoint reconciliation in the material publication transaction."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "personalized_training_materials",
        sa.Column("publish_checkpoint_due_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        """
        UPDATE personalized_training_materials AS material
        SET publish_checkpoint_due_at = now()
        WHERE material.runtime_kind = 'langgraph'
          AND material.quality_status = 'semantic_reviewed'
          AND material.status IN ('ready', 'in_progress', 'completed')
          AND material.graph_thread_id IS NOT NULL
          AND EXISTS (
              SELECT 1
              FROM personalized_material_events AS event
              WHERE event.material_id = material.material_id
                AND event.event_type = 'semantic_review_approved'
                AND event.detail->>'publish_key' IS NOT NULL
                AND (event.detail->>'graph_thread_id' IS NULL
                     OR event.detail->>'graph_thread_id' = material.graph_thread_id)
          )
        """
    )
    op.create_index(
        "ix_personalized_material_publish_checkpoint_due",
        "personalized_training_materials",
        ["publish_checkpoint_due_at", "material_id"],
        postgresql_where=sa.text("publish_checkpoint_due_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_personalized_material_publish_checkpoint_due",
        table_name="personalized_training_materials",
    )
    op.drop_column("personalized_training_materials", "publish_checkpoint_due_at")
