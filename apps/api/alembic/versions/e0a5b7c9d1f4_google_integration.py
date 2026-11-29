"""google integration and client links (FR-AUD-12, FR-AUD-13)

Revision ID: e0a5b7c9d1f4
Revises: d9f4a6b8c0e3
Create Date: 2026-11-29 18:00:00.000000

"""
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = 'e0a5b7c9d1f4'
down_revision: str | Sequence[str] | None = 'd9f4a6b8c0e3'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("integrations", "google_links")


def _base() -> list[Any]:
    return [
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        'integrations', *_base(),
        sa.Column('provider', sa.String(length=20), nullable=False),
        sa.Column('email', sa.String(length=320), nullable=True),
        sa.Column('scopes', sa.String(length=1000), nullable=False),
        sa.Column('config_enc', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='connected', nullable=False),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('connected_by', sa.UUID(), nullable=True),
        sa.Column('connected_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['connected_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'provider'),
    )
    op.create_table(
        'google_links', *_base(),
        sa.Column('client_id', sa.UUID(), nullable=False),
        sa.Column('ga4_property', sa.String(length=100), nullable=True),
        sa.Column('ga4_name', sa.String(length=300), nullable=True),
        sa.Column('gsc_site', sa.String(length=500), nullable=True),
        sa.Column('metrics', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['client_id'], ['clients.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('client_id'),
    )
    for table in TABLES:
        op.create_index(op.f(f'ix_{table}_tenant_id'), table, ['tenant_id'], unique=False)
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
              USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
              WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
            """
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
