"""Add syslog event table for Network Advisor Diagnostics

Revision ID: c7d9a2e13f56
Revises: a3f1e7c89b42
Create Date: 2026-02-14 00:00:00.000000+00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7d9a2e13f56'
down_revision: Union[str, None] = 'a3f1e7c89b42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'advisor_syslog_event',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('device_mac', sa.String(), nullable=True),
        sa.Column('device_name', sa.String(), nullable=True),
        sa.Column('firmware', sa.String(), nullable=True),
        sa.Column('event_type', sa.String(), nullable=False, server_default='unknown'),
        sa.Column('client_mac', sa.String(), nullable=True),
        sa.Column('reason_code', sa.Integer(), nullable=True),
        sa.Column('detail', sa.String(), nullable=True),
        sa.Column('raw_message', sa.String(), nullable=False),
        sa.Column('process_name', sa.String(), nullable=True),
        sa.Column('facility', sa.Integer(), nullable=True),
        sa.Column('severity', sa.Integer(), nullable=True),
        sa.Column('event_time', sa.DateTime(), nullable=False),
        sa.Column('received_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('advisor_syslog_event') as batch_op:
        batch_op.create_index('ix_syslog_client_mac', ['client_mac'])
        batch_op.create_index('ix_syslog_device_mac', ['device_mac'])
        batch_op.create_index('ix_syslog_event_type', ['event_type'])
        batch_op.create_index('ix_syslog_event_time', ['event_time'])


def downgrade() -> None:
    op.drop_table('advisor_syslog_event')
