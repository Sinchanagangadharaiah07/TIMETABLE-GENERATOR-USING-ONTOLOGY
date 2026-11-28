from io import BytesIO
from datetime import time
from pathlib import Path
import shutil

from flask_jwt_extended import create_access_token
from openpyxl import Workbook, load_workbook

from app import create_app
from csv_handler.excel_table_parser import ExcelTableParser
from extensions import db
from models.db_models import Institution, Subject, Teacher, TimeSlot, User


def _create_relational_workbook(path, invalid_foreign_keys=False, extra_mapping_sheet=False):
    workbook = Workbook()
    batches = workbook.active
    batches.title = 'batches'
    batches.append(['Batch_ID', 'Department', 'Semester', 'Section', 'Batch', 'Section_ID'])
    batches.append([
        'BAT001',
        'CSE',
        3,
        'A' if not invalid_foreign_keys else 'Z',
        'B1',
        'SEC001' if not invalid_foreign_keys else 'SEC999',
    ])

    classrooms = workbook.create_sheet('classrooms')
    classrooms.append(['Room_ID', 'Room_Number', 'Room_Type', 'Capacity'])
    classrooms.append(['CR001', '101', 'Classroom', 60])

    faculty = workbook.create_sheet('faculty')
    faculty.append(['Faculty_ID', 'Faculty_Name', 'Department'])
    faculty.append([1001.0, 'Dr. Rao', 'CSE'])

    availability = workbook.create_sheet('faculty_availability')
    availability.append(['Faculty_ID', 'Day', 'Start_Time', 'End_Time', 'Status'])
    availability.append([
        1001 if not invalid_foreign_keys else 'F999',
        'Monday',
        '09:00',
        '10:00',
        'Available',
    ])

    mappings = workbook.create_sheet('faculty_subject')
    mappings.append(['Faculty_ID', 'Subject_Code', 'Section_ID', 'Batch_ID', 'Batch', 'Role'])
    for index in range(22):
        mappings.append([
            1001,
            ' cs101 ',
            ' sec001 ',
            ' bat001 ',
            ' b1 ',
            f'Theory {index + 1}',
        ])
    mappings.append([1001, '21CS733', 'SEC001', 'BAT001', 'B1', 'Theory'])
    if invalid_foreign_keys:
        mappings['C2'] = 'SEC999'
        mappings['D2'] = 'BAT999'
        mappings['E2'] = 'B99'

    programs = workbook.create_sheet('programs')
    programs.append(['Program_ID', 'Department', 'Program_Name'])
    programs.append(['PRG001', 'CSE', 'Computer Science and Engineering'])

    room_availability = workbook.create_sheet('room_availability')
    room_availability.append(['Room_ID', 'Day', 'Start_Time', 'End_Time', 'Status'])
    room_availability.append([
        ' cr001 ' if not invalid_foreign_keys else 'CR999',
        'Monday',
        '09:00',
        '10:00',
        'Available',
    ])

    sections = workbook.create_sheet('sections')
    sections.append(['Section_ID', 'Department', 'Semester', 'Section', 'Strength'])
    sections.append(['SEC001', 'CSE', 3, 'A', 60])

    semester_subjects = workbook.create_sheet('semester_subjects')
    semester_subjects.append(['Semester', 'Subject_Code', 'Mandatory'])
    semester_subjects.append([3, 'CS101' if not invalid_foreign_keys else 'CS999', 'Yes'])

    subjects = workbook.create_sheet('subjects')
    subjects.append(['Subject_Code', 'Subject_Name', 'Semester', 'Department', 'Credits'])
    subjects.append(['CS101', 'Data Structures', 'Semester 3', 'CSE', 4])

    slots = workbook.create_sheet('timetable_slots')
    slots.append(['Slot_ID', 'Start_Time', 'End_Time', 'Duration', 'Type'])
    slots.append(['SLT01', '09:00', '10:00', 60, 'Theory'])
    slots.append(['SLT02', '10:00', '11:00', 60, 'Theory'])
    slots.append(['SLT_SB', '11:00', '11:20', 20, 'Short Break'])
    slots.append(['SLT03', '11:20', '12:20', 60, 'Theory'])
    slots.append(['SLT04', '12:20', '13:20', 60, 'Theory'])
    slots.append(['SLT_LB', '13:20', '14:00', 40, 'Lunch Break'])
    slots.append(['SLT05', '14:00', '15:00', 60, 'Theory'])
    slots.append(['SLT06', '15:00', '16:00', 60, 'Theory'])
    slots.append(['SLT07', '16:00', '17:00', 60, 'Theory'])
    slots.append(['LAB_M1', time(9, 0), time(11, 0), 120, 'Lab'])
    slots.append(['LAB_M2', time(11, 20), time(13, 20), 120, 'Lab'])
    slots.append(['LAB_M3', time(14, 0), time(16, 0), 120, 'Lab'])

    if extra_mapping_sheet:
        alias_mapping = workbook.create_sheet('teacher_subject_mapping')
        alias_mapping.append(['Teacher ID', 'Course Code'])
        alias_mapping.append([1001, 'CS101'])

    workbook.save(path)


def test_relational_workbook_preserves_valid_mappings_and_reports_unmapped_subject(tmp_path):
    workbook_path = tmp_path / 'ontology_timetable.xlsx'
    _create_relational_workbook(workbook_path, extra_mapping_sheet=True)

    parsed = ExcelTableParser.parse_relational_workbook(str(workbook_path))

    assert parsed['is_relational_workbook']
    assert len(parsed['sheets']) == 12
    assert sum(sheet['record_count'] for sheet in parsed['worksheet_counts']) == sum(
        len(records) for records in parsed['data'].values()
    )
    mappings = parsed['data']['faculty_subject']
    assert len(mappings) == 24
    assert mappings[-1]['sheet_name'] == 'teacher_subject_mapping'
    assert mappings[0]['values']['faculty_id'] == '1001'
    assert mappings[0]['values']['subject_code'] == 'cs101'

    subject_error = next(error for error in parsed['errors'] if error['value'] == '21CS733')
    assert subject_error['sheet'] == 'faculty_subject'
    assert subject_error['row'] == 24
    assert subject_error['column'] == 'Subject_Code'
    assert 'Add this subject' in subject_error['suggestion']
    assert 'not changed' in subject_error['suggestion']
    assert mappings[-2]['values']['subject_code'] == '21CS733'


def test_relational_workbook_validates_section_batch_and_other_foreign_keys(tmp_path):
    workbook_path = tmp_path / 'invalid_foreign_keys.xlsx'
    _create_relational_workbook(workbook_path, invalid_foreign_keys=True)

    parsed = ExcelTableParser.parse_relational_workbook(str(workbook_path))

    invalid_references = {
        (error['sheet'], error['column'], str(error['value']))
        for error in parsed['errors']
    }
    assert ('faculty_subject', 'Section_ID', 'SEC999') in invalid_references
    assert ('faculty_subject', 'Batch_ID', 'BAT999') in invalid_references
    assert ('faculty_subject', 'Batch', 'B99') in invalid_references
    assert ('faculty_availability', 'Faculty_ID', 'F999') in invalid_references
    assert ('room_availability', 'Room_ID', 'CR999') in invalid_references
    assert ('semester_subjects', 'Subject_Code', 'CS999') in invalid_references
    assert ('batches', 'Section', 'Z') in invalid_references


def test_explicitly_mapped_subject_passes_workbook_validation(tmp_path):
    workbook_path = tmp_path / 'corrected_workbook.xlsx'
    _create_relational_workbook(workbook_path)
    workbook = load_workbook(workbook_path)
    workbook['faculty_subject']['B24'] = 'CS101'
    workbook.save(workbook_path)

    parsed = ExcelTableParser.parse_relational_workbook(str(workbook_path))

    assert parsed['errors'] == []
    assert len(parsed['data']['faculty_subject']) == 23
    assert len(parsed['data']['timetable_slots']) == 12
    lab_slot = next(
        record['values']
        for record in parsed['data']['timetable_slots']
        if record['values']['slot_id'] == 'LAB_M1'
    )
    assert lab_slot['start_time'] == '09:00'
    assert lab_slot['end_time'] == '11:00'
    assert lab_slot['duration'] == 120
    assert lab_slot['type'] == 'Lab'


def test_invalid_timetable_slot_time_has_sheet_row_column_and_reason(tmp_path):
    workbook_path = tmp_path / 'invalid_slot_time.xlsx'
    _create_relational_workbook(workbook_path)
    workbook = load_workbook(workbook_path)
    workbook['faculty_subject']['B24'] = 'CS101'
    workbook['timetable_slots']['B2'] = '9am-ish'
    workbook.save(workbook_path)

    parsed = ExcelTableParser.parse_relational_workbook(str(workbook_path))

    error = next(error for error in parsed['errors'] if error['sheet'] == 'timetable_slots')
    assert error['row'] == 2
    assert error['column'] == 'Start_Time'
    assert error['value'] == '9am-ish'
    assert 'expected a valid time' in error['message']


def test_corrected_relational_workbook_upload_requires_confirmation_and_imports_all_sheets(tmp_path):
    workbook_path = tmp_path / 'ontology_timetable.xlsx'
    _create_relational_workbook(workbook_path)
    original_bytes = workbook_path.read_bytes()

    app = create_app('testing')
    app.config['UPLOAD_FOLDER'] = str(tmp_path / 'uploads')
    ontology_path = tmp_path / 'academic-timetable.owl'
    shutil.copyfile(
        Path(__file__).parents[1] / 'ontology' / 'academic-timetable.owl',
        ontology_path,
    )
    app.config['ONTOLOGY_FILE_PATH'] = str(ontology_path)
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        institution = Institution(
            name='Workbook Import Test',
            code='WIT',
            email='admin@example.com',
        )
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

        def upload(content, confirm_overwrite=False):
            form_data = {'file': (BytesIO(content), 'ontology_timetable.xlsx')}
            if confirm_overwrite:
                form_data['confirm_overwrite'] = 'true'
            return client.post(
                '/api/resource/upload-csv',
                data=form_data,
                headers={'Authorization': f'Bearer {token}'},
                content_type='multipart/form-data',
            )

        invalid_response = upload(original_bytes)
        assert invalid_response.status_code == 422
        issue = invalid_response.get_json()['errors'][0]
        assert (issue['sheet'], issue['row'], issue['column'], issue['value']) == (
            'faculty_subject',
            24,
            'Subject_Code',
            '21CS733',
        )
        assert Teacher.query.count() == 0

        workbook = load_workbook(workbook_path)
        workbook['faculty_subject']['B24'] = 'CS101'
        corrected = BytesIO()
        workbook.save(corrected)
        corrected_bytes = corrected.getvalue()

        confirmation_response = upload(corrected_bytes)
        assert confirmation_response.status_code == 409
        assert confirmation_response.get_json()['confirmation_required'] is True
        assert Teacher.query.count() == 0

        imported_response = upload(corrected_bytes, confirm_overwrite=True)
        assert imported_response.status_code == 200, imported_response.get_json()
        imported = imported_response.get_json()
        assert len(imported['detected_sheets']) == 11
        assert len(imported['resource_counts']) == 11
        assert imported['resource_counts']['faculty_subject'] == 23
        assert imported['resource_counts']['timetable_slots'] == 12
        assert TimeSlot.query.count() == 12
        assert TimeSlot.query.filter_by(is_active=False).count() == 2
        assert TimeSlot.query.filter_by(
            start_time=time(9, 0),
            end_time=time(11, 0),
        ).one().duration_minutes == 120
        teacher = Teacher.query.one()
        assert [subject.code for subject in teacher.subjects] == ['CS101']
        assert Subject.query.one().code == 'CS101'
