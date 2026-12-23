"""Local freight message classification and reply drafts."""

from alembic import op
import sqlalchemy as sa

revision = "4e3f983be2b1"
down_revision = "d03af21982bc"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "freight_draft_records",
        sa.Column("inbox_id", sa.String(120), primary_key=True),
        sa.Column("message_id", sa.String(512), primary_key=True),
        sa.Column("sender", sa.String(320), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("draft_body", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(decision = 'draft' AND draft_body IS NOT NULL) OR "
            "(decision IN ('unrelated', 'no_reply') AND draft_body IS NULL)",
            name="ck_freight_draft_record_decision",
        ),
    )


def downgrade():
    op.drop_table("freight_draft_records")
