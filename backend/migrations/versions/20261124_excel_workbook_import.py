"""Persist imported workbook identities, batches, and program metadata.

Revision ID: 20261124workbook
Revises: 20260810batch
Create Date: 2026-11-24
"""
from alembic import op
import sqlalchemy as sa


revision = '20261124workbook'
down_revision = '20260810batch'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('subjects', schema=None) as batch_op:
        batch_op.alter_column(
            'credits',
            existing_type=sa.Integer(),
            type_=sa.Float(),
            existing_nullable=False,
        )
        batch_op.add_column(sa.Column('lab_hours', sa.Float(), nullable=True))

    with op.batch_alter_table('sections', schema=None) as batch_op:
        batch_op.add_column(sa.Column('department_id', sa.String(length=36), nullable=True))
        batch_op.create_foreign_key(
            'fk_sections_department_id',
            'departments',
            ['department_id'],
            ['id'],
        )

    op.create_table(
        'academic_programs',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('institution_id', sa.String(length=36), nullable=False),
        sa.Column('department_id', sa.String(length=36), nullable=False),
        sa.Column('external_id', sa.String(length=50), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('duration', sa.String(length=100), nullable=True),
        sa.Column('scheme', sa.String(length=100), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['department_id'], ['departments.id']),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('institution_id', 'external_id', name='unique_program_per_institution'),
    )

    op.create_table(
        'student_batches',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('institution_id', sa.String(length=36), nullable=False),
        sa.Column('section_id', sa.String(length=36), nullable=False),
        sa.Column('external_id', sa.String(length=50), nullable=False),
        sa.Column('batch_code', sa.String(length=30), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id']),
        sa.ForeignKeyConstraint(['section_id'], ['sections.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('institution_id', 'external_id', name='unique_batch_per_institution'),
        sa.UniqueConstraint('section_id', 'batch_code', name='unique_batch_code_per_section'),
    )

    op.create_table(
        'workbook_import_records',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('institution_id', sa.String(length=36), nullable=False),
        sa.Column('sheet_name', sa.String(length=100), nullable=False),
        sa.Column('record_key', sa.String(length=255), nullable=False),
        sa.Column('row_number', sa.Integer(), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'institution_id',
            'sheet_name',
            'record_key',
            name='unique_workbook_record_per_sheet',
        ),
    )


def downgrade():
    op.drop_table('workbook_import_records')
    op.drop_table('student_batches')
    op.drop_table('academic_programs')

    with op.batch_alter_table('sections', schema=None) as batch_op:
        batch_op.drop_constraint('fk_sections_department_id', type_='foreignkey')
        batch_op.drop_column('department_id')

    with op.batch_alter_table('subjects', schema=None) as batch_op:
        batch_op.drop_column('lab_hours')
        batch_op.alter_column(
            'credits',
            existing_type=sa.Float(),
            type_=sa.Integer(),
            existing_nullable=False,
        )
