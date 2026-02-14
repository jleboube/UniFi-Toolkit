"""Add multi-floor support and recommended placements

Revision ID: a3f1e7c89b42
Revises: 785d812e2ea3
Create Date: 2026-02-12 00:00:00.000000+00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a3f1e7c89b42'
down_revision: Union[str, None] = '785d812e2ea3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add multi-floor columns to advisor_floorplan
    with op.batch_alter_table('advisor_floorplan', schema=None) as batch_op:
        batch_op.add_column(sa.Column('floor_number', sa.Integer(), nullable=False, server_default='1'))
        batch_op.add_column(sa.Column('floor_label', sa.String(), nullable=True))
        batch_op.add_column(sa.Column('square_feet', sa.Integer(), nullable=True))
        batch_op.create_unique_constraint('uq_floor_number', ['floor_number'])

    # Create advisor_recommended_placement table
    op.create_table('advisor_recommended_placement',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('floorplan_id', sa.Integer(), nullable=False),
        sa.Column('x_percent', sa.Float(), nullable=False),
        sa.Column('y_percent', sa.Float(), nullable=False),
        sa.Column('reason', sa.String(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['floorplan_id'], ['advisor_floorplan.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    # Drop advisor_recommended_placement table
    op.drop_table('advisor_recommended_placement')

    # Remove multi-floor columns from advisor_floorplan
    with op.batch_alter_table('advisor_floorplan', schema=None) as batch_op:
        batch_op.drop_constraint('uq_floor_number', type_='unique')
        batch_op.drop_column('square_feet')
        batch_op.drop_column('floor_label')
        batch_op.drop_column('floor_number')
