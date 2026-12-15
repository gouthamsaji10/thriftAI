"""budgets and alerts

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-15 13:40:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0003'
down_revision: Union[str, None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'budgets',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('scope', sa.String(length=20), nullable=False),
        sa.Column('target', sa.String(length=200), nullable=False),
        sa.Column('period', sa.String(length=20), server_default='monthly', nullable=False),
        sa.Column('limit_aud', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('thresholds', sa.JSON(), nullable=False),
        sa.Column('action', sa.String(length=20), server_default='warn', nullable=False),
        sa.Column('emails', sa.JSON(), nullable=False),
        sa.Column('slack_channels', sa.JSON(), nullable=False),
        sa.Column('teams_channels', sa.JSON(), nullable=False),
        sa.Column('enabled', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column('created_by', sa.String(length=200), nullable=True),
        sa.Column('updated_by', sa.String(length=200), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('scope', 'target', 'period', name='uq_budget_scope_target_period'),
    )
    op.create_index(op.f('ix_budgets_target'), 'budgets', ['target'], unique=False)

    op.create_table(
        'budget_alerts',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('budget_id', sa.Integer(), nullable=False),
        sa.Column('period_start', sa.Date(), nullable=False),
        sa.Column('threshold', sa.Integer(), nullable=False),
        sa.Column('spend_aud', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('limit_aud', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('deliveries', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['budget_id'], ['budgets.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('budget_id', 'period_start', 'threshold', name='uq_budget_alert_once'),
    )
    op.create_index(op.f('ix_budget_alerts_budget_id'), 'budget_alerts', ['budget_id'], unique=False)
    op.create_index(op.f('ix_budget_alerts_created_at'), 'budget_alerts', ['created_at'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_budget_alerts_created_at'), table_name='budget_alerts')
    op.drop_index(op.f('ix_budget_alerts_budget_id'), table_name='budget_alerts')
    op.drop_table('budget_alerts')
    op.drop_index(op.f('ix_budgets_target'), table_name='budgets')
    op.drop_table('budgets')
