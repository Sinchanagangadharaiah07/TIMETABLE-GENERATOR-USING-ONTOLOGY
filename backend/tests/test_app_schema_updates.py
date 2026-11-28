from sqlalchemy import inspect, text

from app import create_app, ensure_lightweight_schema_updates
from extensions import db


def test_sqlite_schema_update_adds_missing_section_department_reference():
    app = create_app('testing')

    with app.app_context():
        db.drop_all()
        with db.engine.begin() as connection:
            connection.execute(text('CREATE TABLE users (id VARCHAR(36) PRIMARY KEY)'))
            connection.execute(text('CREATE TABLE departments (id VARCHAR(36) PRIMARY KEY)'))
            connection.execute(text(
                'CREATE TABLE sections ('
                'id VARCHAR(36) PRIMARY KEY, '
                'semester_id VARCHAR(36), '
                'name VARCHAR(100), '
                'student_count INTEGER, '
                'created_at DATETIME)'
            ))

        ensure_lightweight_schema_updates()

        section_columns = {
            column['name']
            for column in inspect(db.engine).get_columns('sections')
        }
        section_foreign_keys = inspect(db.engine).get_foreign_keys('sections')
        assert 'department_id' in section_columns
        assert any(
            foreign_key['referred_table'] == 'departments'
            and foreign_key['constrained_columns'] == ['department_id']
            for foreign_key in section_foreign_keys
        )
