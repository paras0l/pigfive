"""Change registered learners' invitation code prefix to PIG."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE learners
        SET invite_code = 'PIG-' || substr(invite_code, 6)
        WHERE account_type = 'registered' AND invite_code LIKE 'BINN-%'
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE learners
        SET invite_code = 'BINN-' || substr(invite_code, 5)
        WHERE account_type = 'registered' AND invite_code LIKE 'PIG-%'
    """)
