"""Allow a custom model token limit for each learner."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("learners", sa.Column("token_limit_override", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_learners_token_limit_override", "learners", "token_limit_override > 0"
    )


def downgrade() -> None:
    op.drop_constraint("ck_learners_token_limit_override", "learners", type_="check")
    op.drop_column("learners", "token_limit_override")
