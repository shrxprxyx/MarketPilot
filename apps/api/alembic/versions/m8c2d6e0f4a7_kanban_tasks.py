"""Kanban tasks and the strategy-task link (FR-COL-01, FR-STR-05)

Revision ID: m8c2d6e0f4a7
Revises: l7b1c5d9e3f6
Create Date: 2026-12-04 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "m8c2d6e0f4a7"
down_revision: str | Sequence[str] | None = "l7b1c5d9e3f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tasks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("strategy_task_id", sa.UUID(), nullable=True),
        sa.Column("strategy_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("status", sa.String(length=10), server_default="todo", nullable=False),
        sa.Column("priority", sa.String(length=2), server_default="p3", nullable=False),
        sa.Column("assignee_id", sa.UUID(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("effort_hours", sa.Numeric(precision=5, scale=1), nullable=True),
        sa.Column("position", sa.Float(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["strategy_task_id"], ["strategy_tasks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["strategy_id"], ["strategies.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assignee_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("strategy_task_id"),
    )
    op.create_index(op.f("ix_tasks_tenant_id"), "tasks", ["tenant_id"], unique=False)
    op.create_index("ix_tasks_tenant_status_position", "tasks", ["tenant_id", "status", "position"], unique=False)
    op.create_index("ix_tasks_tenant_assignee", "tasks", ["tenant_id", "assignee_id"], unique=False)
    op.create_index("ix_tasks_client_status", "tasks", ["client_id", "status"], unique=False)
    op.create_index("ix_tasks_strategy", "tasks", ["strategy_id"], unique=False)

    op.add_column("strategy_tasks", sa.Column("task_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_strategy_tasks_task", "strategy_tasks", "tasks", ["task_id"], ["id"], ondelete="SET NULL"
    )

    op.execute("ALTER TABLE tasks ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tasks FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON tasks
          USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
          WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        """
    )


def downgrade() -> None:
    op.drop_constraint("fk_strategy_tasks_task", "strategy_tasks", type_="foreignkey")
    op.drop_column("strategy_tasks", "task_id")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON tasks")
    op.drop_table("tasks")
