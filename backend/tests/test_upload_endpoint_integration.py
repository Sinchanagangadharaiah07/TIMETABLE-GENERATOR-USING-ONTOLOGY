from io import BytesIO
from flask_jwt_extended import create_access_token
from openpyxl import Workbook

from app import create_app
from extensions import db
from models.db_models import ClassSession, Institution, User


def test_relational_workbook_upload_creates_timetable_sessions():
    app = create_app('testing')
    client = app.test_client()
    workbook = Workbook()
    teachers = workbook.active
    teachers.title = 'teachers'
    teachers.append(['Faculty ID', 'Faculty Name'])
    teachers.append(['F001', 'Dr. Rao'])
    mapping = workbook.create_sheet('teacher_subject_mapping')
    mapping.append(['Faculty ID', 'Subject Code'])
    mapping.append(['F001', 'CS301'])
    workload = workbook.create_sheet('subject_workload')
    workload.append(['Subject Code', 'Hours/Week'])
    workload.append(['CS301', 1])
    batches = workbook.create_sheet('batch_details')
    batches.append(['Department', 'Semester', 'Section'])
    batches.append(['CSE', 3, 'A'])
    rooms = workbook.create_sheet('classrooms')
    rooms.append(['Room ID', 'Room Name', 'Room Type'])
    rooms.append(['R001', '101', 'Classroom'])
    payload = BytesIO()
    workbook.save(payload)
    workbook_bytes = payload.getvalue()

    with app.app_context():
        db.drop_all()
        db.create_all()
        institution = Institution(name='Upload Test Institute', code='UTI', email='admin@example.com')
        db.session.add(institution)
        db.session.flush()
        admin = User(
            institution_id=institution.id,
            email='admin@example.com',
            password_hash='not-used-in-test',
            first_name='Admin',
            role='admin',
        )
        db.session.add(admin)
        db.session.commit()
        token = create_access_token(
            identity=admin.id,
            additional_claims={
                'institution_id': institution.id,
                'institution_code': institution.code,
                'role': 'admin',
            },
        )

        def upload(confirm_overwrite=False):
            form_data = {'file': (BytesIO(workbook_bytes), 'relational_timetable.xlsx')}
            if confirm_overwrite:
                form_data['confirm_overwrite'] = 'true'
            return client.post(
                '/api/resource/upload-csv',
                data=form_data,
                headers={'Authorization': f'Bearer {token}'},
                content_type='multipart/form-data',
            )

        response = upload()
        assert response.status_code == 409
        assert response.get_json()['confirmation_required'] is True
        assert ClassSession.query.count() == 0

        response = upload(confirm_overwrite=True)
        assert response.status_code == 200, response.get_json()
        assert response.get_json()['record_count'] > 0
        assert ClassSession.query.count() > 0
