"""Add Bot Rooms workers, tasks and logs."""

from alembic import op
import sqlalchemy as sa

revision = "b19f542616a1"
down_revision = "d03af21982bc"
branch_labels = None
depends_on = None

current_task_fk = "fk_bot_workers_current_task_id"


def upgrade():
    sqlite = op.get_context().dialect.name == "sqlite"
    inline_fk = (
        (
            sa.ForeignKeyConstraint(
                ["current_task_id"], ["bot_tasks.id"], name=current_task_fk
            ),
        )
        if sqlite
        else ()
    )
    op.create_table(
        "bot_workers",
        sa.Column("id", sa.String(120), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("host", sa.String(255)),
        sa.Column("room", sa.String(20), server_default="idle", nullable=False),
        sa.Column("status", sa.String(24), server_default="online", nullable=False),
        sa.Column("current_task_id", sa.Integer()),
        sa.Column("current_action", sa.String(255)),
        sa.Column("vnc_url", sa.Text()),
        sa.Column("screenshot_b64", sa.Text()),
        sa.Column("screenshot_at", sa.DateTime(timezone=True)),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        *inline_fk,
    )
    op.create_table(
        "bot_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("room", sa.String(20), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text()),
        sa.Column("status", sa.String(24), server_default="queued", nullable=False),
        sa.Column(
            "requires_approval", sa.Boolean(), server_default=sa.true(), nullable=False
        ),
        sa.Column("worker_id", sa.String(120), sa.ForeignKey("bot_workers.id")),
        sa.Column("draft_preview", sa.Text()),
        sa.Column("result_summary", sa.Text()),
        sa.Column("error_message", sa.Text()),
        sa.Column("created_by", sa.String(120)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    if not sqlite:
        op.create_foreign_key(
            current_task_fk, "bot_workers", "bot_tasks", ["current_task_id"], ["id"]
        )
    op.create_index("ix_bot_tasks_status", "bot_tasks", ["status"])
    op.create_table(
        "bot_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("worker_id", sa.String(120)),
        sa.Column("task_id", sa.Integer()),
        sa.Column("room", sa.String(20), server_default="idle", nullable=False),
        sa.Column("level", sa.String(20), server_default="info", nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("bot_logs")
    if op.get_context().dialect.name != "sqlite":
        op.drop_constraint(current_task_fk, "bot_workers", type_="foreignkey")
    op.drop_table("bot_tasks")
    op.drop_table("bot_workers")
