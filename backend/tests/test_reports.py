from datetime import date, time

import pytest
from flask_jwt_extended import create_access_token

from app import create_app
from extensions import db
from models.db_models import (
    ClassSession,
    Department,
    Institution,
    Room,
    Section,
    Semester,
    Subject,
    Teacher,
    TimeSlot,
    Timetable,
    User,
    UnavailableSlot,
)


@pytest.fixture(scope="module")
def reports_app():
    return create_app("testing")


@pytest.fixture
def report_environment(reports_app):
    app = reports_app
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()

        institution = Institution(
            name="Report Test Institute",
            code="RTI",
            email="reports@example.com",
        )
        db.session.add(institution)
        db.session.flush()
        department = Department(
            institution_id=institution.id,
            name="Computer Science",
            code="CS",
        )
        semester = Semester(
            institution_id=institution.id,
            name="Semester 1",
            semester_number=1,
            start_date=date(2025, 8, 1),
            end_date=date(2026, 1, 31),
        )
        db.session.add_all([department, semester])
        db.session.flush()

        admin_user = User(
            institution_id=institution.id,
            email="admin@reports.example",
            password_hash="unused",
            first_name="Report",
            last_name="Admin",
            role="admin",
        )
        faculty_user = User(
            institution_id=institution.id,
            email="faculty@reports.example",
            password_hash="unused",
            first_name="Ada",
            last_name="Faculty",
            role="teacher",
        )
        idle_user = User(
            institution_id=institution.id,
            email="idle@reports.example",
            password_hash="unused",
            first_name="No",
            last_name="Classes",
            role="teacher",
        )
        db.session.add_all([admin_user, faculty_user, idle_user])
        db.session.flush()
        teacher = Teacher(
            user_id=faculty_user.id,
            department_id=department.id,
            employee_id="F001",
            max_hours_per_day=6,
            max_hours_per_week=20,
            prefers_morning=True,
            prefers_evening=False,
        )
        idle_teacher = Teacher(
            user_id=idle_user.id,
            department_id=department.id,
            employee_id="F002",
            max_hours_per_day=6,
            max_hours_per_week=20,
        )
        section = Section(
            semester_id=semester.id,
            name="A",
            student_count=25,
        )
        db.session.add_all([teacher, idle_teacher, section])
        db.session.flush()

        theory = Subject(
            department_id=department.id,
            name="Algorithms",
            code="CS101",
            credits=1,
            hours_per_week=1,
            requires_lab=False,
        )
        lab = Subject(
            department_id=department.id,
            name="Programming Lab",
            code="CS102L",
            credits=2,
            hours_per_week=2,
            requires_lab=True,
        )
        db.session.add_all([theory, lab])
        db.session.flush()
        teacher.subjects.extend([theory, lab])
        section.subjects.extend([theory, lab])

        classroom = Room(
            institution_id=institution.id,
            name="Classroom 101",
            room_number="101",
            capacity=40,
            room_type="lecture",
        )
        lab_room = Room(
            institution_id=institution.id,
            name="Computer Lab",
            room_number="L101",
            capacity=30,
            room_type="lab",
        )
        db.session.add_all([classroom, lab_room])
        slots = [
            TimeSlot(
                institution_id=institution.id,
                start_time=time(9, 0),
                end_time=time(10, 0),
                duration_minutes=60,
                slot_order=1,
            ),
            TimeSlot(
                institution_id=institution.id,
                start_time=time(10, 0),
                end_time=time(11, 0),
                duration_minutes=60,
                slot_order=2,
            ),
            TimeSlot(
                institution_id=institution.id,
                start_time=time(11, 20),
                end_time=time(12, 20),
                duration_minutes=60,
                slot_order=3,
            ),
        ]
        timetable = Timetable(
            institution_id=institution.id,
            semester_id=semester.id,
            name="Semester 1 timetable",
            is_active=True,
        )
        db.session.add_all(slots + [timetable])
        db.session.flush()
        theory_session = ClassSession(
            subject_id=theory.id,
            teacher_id=teacher.id,
            section_id=section.id,
            room_id=classroom.id,
            time_slot_id=slots[0].id,
            day_of_week="Tuesday",
            timetable_id=timetable.id,
            is_scheduled=True,
            duration_slots=1,
        )
        lab_session = ClassSession(
            subject_id=lab.id,
            teacher_id=teacher.id,
            section_id=section.id,
            room_id=lab_room.id,
            time_slot_id=slots[0].id,
            day_of_week="Monday",
            timetable_id=timetable.id,
            is_scheduled=True,
            duration_slots=2,
            batch="B1",
        )
        db.session.add_all([theory_session, lab_session])
        db.session.commit()

        admin_token = create_access_token(
            identity=admin_user.id,
            additional_claims={
                "institution_id": institution.id,
                "role": "admin",
            },
        )
        teacher_token = create_access_token(
            identity=faculty_user.id,
            additional_claims={
                "institution_id": institution.id,
                "role": "teacher",
            },
        )
        ids = {
            "institution": institution.id,
            "department": department.id,
            "semester": semester.id,
            "teacher": teacher.id,
            "idle_teacher": idle_teacher.id,
            "section": section.id,
            "theory": theory.id,
            "classroom": classroom.id,
            "theory_slot": slots[0].id,
            "timetable": timetable.id,
            "theory_session": theory_session.id,
            "lab_session": lab_session.id,
        }

    yield client, admin_token, teacher_token, ids

    with app.app_context():
        db.session.remove()
        db.drop_all()


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_faculty_workload_counts_lab_as_one_session_and_two_hours(report_environment):
    client, admin_token, _, ids = report_environment
    response = client.get(
        f"/api/reports/faculty-workload?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )

    assert response.status_code == 200, response.get_json()
    report = response.get_json()
    faculty = next(row for row in report["faculty"] if row["faculty_id"] == ids["teacher"])
    assert faculty["expected_hours_per_week"] == 20
    assert faculty["expected_sessions_per_week"] == 2
    assert faculty["actual_hours_per_week"] == 3
    assert faculty["theory_sessions"] == 1
    assert faculty["lab_sessions"] == 1
    assert faculty["teaching_periods"] == 3
    assert faculty["theory_hours"] == 1
    assert faculty["lab_hours"] == 2
    assert faculty["project_hours"] == 0
    assert faculty["availability_status"] == "Availability data not provided"
    assert faculty["workload_status"] == "Underloaded"
    assert faculty["remaining_workload_hours"] == 17
    assert faculty["excess_workload_hours"] == 0
    idle = next(
        row for row in response.get_json()["faculty"]
        if row["faculty_id"] == ids["idle_teacher"]
    )
    assert idle["actual_hours_per_week"] == 0
    assert idle["expected_hours_per_week"] == 20
    assert idle["availability_status"] == "Availability data not provided"
    assert idle["workload_status"] == "Underloaded"
    assert idle["remaining_workload_hours"] == 20
    assert report["summary"]["underloaded"] == 2
    assert report["summary"]["normal_load"] == 0
    assert report["summary"]["overloaded"] == 0
    assert report["summary"]["cannot_determine"] == 0


def test_faculty_workload_uses_each_maximum_for_normal_and_underloaded_statuses(report_environment):
    client, admin_token, _, ids = report_environment
    app = client.application
    with app.app_context():
        teacher = db.session.get(Teacher, ids["teacher"])
        idle_teacher = db.session.get(Teacher, ids["idle_teacher"])
        teacher.max_hours_per_week = 3
        idle_teacher.max_hours_per_week = 16
        db.session.commit()

    response = client.get(
        f"/api/reports/faculty-workload?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )

    assert response.status_code == 200, response.get_json()
    report = response.get_json()
    faculty = {row["faculty_id"]: row for row in report["faculty"]}
    assert faculty[ids["teacher"]]["actual_hours_per_week"] == 3
    assert faculty[ids["teacher"]]["workload_status"] == "Normal Load"
    assert faculty[ids["teacher"]]["remaining_workload_hours"] == 0
    assert faculty[ids["idle_teacher"]]["actual_hours_per_week"] == 0
    assert faculty[ids["idle_teacher"]]["expected_hours_per_week"] == 16
    assert faculty[ids["idle_teacher"]]["workload_status"] == "Underloaded"
    assert faculty[ids["idle_teacher"]]["remaining_workload_hours"] == 16
    assert report["summary"]["normal_load"] == 1
    assert report["summary"]["underloaded"] == 1
    assert report["summary"]["overloaded"] == 0

    detail_response = client.get(
        f"/api/teachers/{ids['teacher']}/workload",
        headers=_headers(admin_token),
    )
    assert detail_response.status_code == 200, detail_response.get_json()
    detail_summary = detail_response.get_json()
    assert detail_summary["actual_hours_per_week"] == faculty[ids["teacher"]]["actual_hours_per_week"]
    assert detail_summary["expected_hours_per_week"] == faculty[ids["teacher"]]["expected_hours_per_week"]
    assert detail_summary["workload_status"] == faculty[ids["teacher"]]["workload_status"]


def test_faculty_workload_without_maximum_remains_undetermined(report_environment):
    client, admin_token, _, ids = report_environment
    app = client.application
    with app.app_context():
        idle_teacher = db.session.get(Teacher, ids["idle_teacher"])
        idle_teacher.max_hours_per_week = None
        db.session.commit()

    response = client.get(
        f"/api/reports/faculty-workload?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )

    assert response.status_code == 200, response.get_json()
    report = response.get_json()
    idle = next(row for row in report["faculty"] if row["faculty_id"] == ids["idle_teacher"])
    assert idle["expected_hours_per_week"] is None
    assert idle["workload_status"].startswith("Cannot determine")
    assert idle["remaining_workload_hours"] is None


def test_faculty_workload_aggregates_all_semesters_and_separates_project_hours(report_environment):
    client, admin_token, _, ids = report_environment
    app = client.application
    with app.app_context():
        sem2 = Semester(
            institution_id=ids["institution"],
            name="Semester 2",
            semester_number=2,
            start_date=date(2025, 8, 1),
            end_date=date(2026, 1, 31),
        )
        db.session.add(sem2)
        db.session.flush()
        sec2 = Section(semester_id=sem2.id, name="A", student_count=30)
        proj = Subject(
            department_id=ids["department"],
            name="Mini Project",
            code="BCS586",
            credits=2,
            hours_per_week=2,
            requires_lab=True,
            lab_hours=2,
        )
        db.session.add_all([sec2, proj])
        db.session.flush()
        sec2.subjects.append(proj)
        tt2 = Timetable(
            institution_id=ids["institution"],
            semester_id=sem2.id,
            name="Semester 2 timetable",
            is_active=True,
        )
        db.session.add(tt2)
        db.session.flush()
        lab_room = Room.query.filter_by(institution_id=ids["institution"], room_type="lab").first()
        proj_session = ClassSession(
            subject_id=proj.id,
            teacher_id=ids["teacher"],
            secondary_teacher_id=ids["idle_teacher"],
            section_id=sec2.id,
            room_id=lab_room.id,
            time_slot_id=ids["theory_slot"],
            day_of_week="Wednesday",
            timetable_id=tt2.id,
            is_scheduled=True,
            duration_slots=2,
            batch="B1",
        )
        db.session.add(proj_session)
        db.session.commit()

    response = client.get(
        "/api/reports/faculty-workload",
        headers=_headers(admin_token),
    )
    assert response.status_code == 200, response.get_json()
    rows = {row["faculty_id"]: row for row in response.get_json()["faculty"]}
    main_row = rows[ids["teacher"]]
    co_row = rows[ids["idle_teacher"]]
    assert main_row["theory_hours"] == 1
    assert main_row["lab_hours"] == 2
    assert main_row["project_hours"] == 2
    assert main_row["actual_hours_per_week"] == 5
    assert co_row["project_hours"] == 2
    assert co_row["actual_hours_per_week"] == 2


def test_accuracy_uses_dynamic_checks_and_reports_lab_session_once(report_environment):
    client, admin_token, _, ids = report_environment
    response = client.get(
        f"/api/reports/timetable-accuracy?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )

    assert response.status_code == 200, response.get_json()
    report = response.get_json()
    assert report["summary"]["total_scheduled_sessions"] == 2
    assert report["summary"]["total_theory_sessions"] == 1
    assert report["summary"]["total_lab_sessions"] == 1
    assert report["summary"]["total_teaching_hours"] == 3
    assert report["summary"]["validation_status"] == "VALID"
    assert report["summary"]["hard_compliance_pct"] == 100
    assert report["summary"]["soft_satisfaction_pct"] == 100
    assert report["summary"]["overall_quality_score"] == 100
    assert not report["violations"]


def test_accuracy_detects_overlapping_faculty_room_and_section_assignments(report_environment):
    client, admin_token, _, ids = report_environment
    app = client.application
    with app.app_context():
        duplicate = ClassSession(
            subject_id=ids["theory"],
            teacher_id=ids["teacher"],
            section_id=ids["section"],
            room_id=ids["classroom"],
            time_slot_id=ids["theory_slot"],
            day_of_week="Tuesday",
            timetable_id=ids["timetable"],
            is_scheduled=True,
            duration_slots=1,
        )
        db.session.add(duplicate)
        db.session.commit()

    response = client.get(
        f"/api/reports/timetable-accuracy?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )

    assert response.status_code == 200, response.get_json()
    report = response.get_json()
    assert report["summary"]["validation_status"] == "INVALID"
    failed_constraints = {item["constraint"] for item in report["violations"]}
    assert {"Faculty conflict", "Room conflict", "Section conflict"} <= failed_constraints
    assert all(item["session_id"] for item in report["violations"])
    assert all(item["conflicting_session_id"] for item in report["violations"])


def test_incomplete_lab_is_reported_as_incomplete(report_environment):
    client, admin_token, _, ids = report_environment
    app = client.application
    with app.app_context():
        lab_session = db.session.get(ClassSession, ids["lab_session"])
        lab_session.is_scheduled = False
        db.session.commit()

    accuracy_response = client.get(
        f"/api/reports/timetable-accuracy?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )

    assert accuracy_response.status_code == 200
    report = accuracy_response.get_json()
    assert report["summary"]["validation_status"] == "INCOMPLETE"
    assert report["summary"]["hard_compliance_pct"] < 100
    assert any(item["constraint"] == "Required lab sessions" for item in report["violations"])


def test_weekly_limit_marks_faculty_overloaded_and_timetable_invalid(report_environment):
    client, admin_token, _, ids = report_environment
    app = client.application
    with app.app_context():
        teacher = db.session.get(Teacher, ids["teacher"])
        teacher.max_hours_per_week = 2
        db.session.commit()

    workload_response = client.get(
        f"/api/reports/faculty-workload?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )
    accuracy_response = client.get(
        f"/api/reports/timetable-accuracy?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )

    assert workload_response.status_code == 200
    overloaded = workload_response.get_json()["faculty"][0]
    assert overloaded["workload_status"] == "Overloaded"
    assert overloaded["expected_hours_per_week"] == 2
    assert overloaded["remaining_workload_hours"] == 0
    assert overloaded["excess_workload_hours"] == 1
    report = accuracy_response.get_json()
    assert report["summary"]["validation_status"] == "INVALID"
    assert any(
        item["constraint"] == "Maximum weekly faculty hours"
        for item in report["violations"]
    )


def test_soft_preferences_use_configurable_weights(report_environment):
    client, admin_token, _, ids = report_environment
    app = client.application
    original_weights = (
        app.config["REPORT_HARD_WEIGHT"],
        app.config["REPORT_SOFT_WEIGHT"],
    )
    with app.app_context():
        teacher = db.session.get(Teacher, ids["teacher"])
        idle_teacher = db.session.get(Teacher, ids["idle_teacher"])
        teacher.max_hours_per_week = 3
        teacher.prefers_morning = False
        teacher.prefers_evening = True
        idle_teacher.max_hours_per_week = None
        db.session.commit()
    app.config["REPORT_HARD_WEIGHT"] = 0.7
    app.config["REPORT_SOFT_WEIGHT"] = 0.3
    try:
        response = client.get(
            f"/api/reports/timetable-accuracy?timetable_id={ids['timetable']}",
            headers=_headers(admin_token),
        )
    finally:
        app.config["REPORT_HARD_WEIGHT"], app.config["REPORT_SOFT_WEIGHT"] = original_weights

    report = response.get_json()
    assert response.status_code == 200
    assert report["summary"]["hard_compliance_pct"] == 100
    assert report["summary"]["soft_satisfaction_pct"] == 0
    assert report["summary"]["overall_quality_score"] == 70


def test_room_capacity_and_faculty_unavailability_are_detected(report_environment):
    client, admin_token, _, ids = report_environment
    app = client.application
    with app.app_context():
        classroom = db.session.get(Room, ids["classroom"])
        classroom.capacity = 10
        classroom.room_type = "lab"
        db.session.add(UnavailableSlot(
            teacher_id=ids["teacher"],
            day_of_week="Tuesday",
            start_time=time(9, 0),
            end_time=time(10, 0),
            reason="Configured unavailable period",
        ))
        db.session.commit()

    response = client.get(
        f"/api/reports/timetable-accuracy?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )

    assert response.status_code == 200
    failed_constraints = {item["constraint"] for item in response.get_json()["violations"]}
    assert "Room capacity" in failed_constraints
    assert "Room type" in failed_constraints
    assert "Faculty availability" in failed_constraints


def test_single_period_lab_block_fails_lab_duration_validation(report_environment):
    client, admin_token, _, ids = report_environment
    app = client.application
    with app.app_context():
        lab_session = db.session.get(ClassSession, ids["lab_session"])
        lab_session.duration_slots = 1
        db.session.commit()

    response = client.get(
        f"/api/reports/timetable-accuracy?timetable_id={ids['timetable']}",
        headers=_headers(admin_token),
    )

    assert response.status_code == 200
    report = response.get_json()
    assert report["summary"]["validation_status"] == "INCOMPLETE"
    assert any(item["constraint"] == "Lab duration and room" for item in report["violations"])


def test_reports_require_admin_and_are_scoped_to_institution(report_environment):
    client, admin_token, teacher_token, ids = report_environment
    forbidden = client.get(
        f"/api/reports/faculty-workload?timetable_id={ids['timetable']}",
        headers=_headers(teacher_token),
    )
    allowed = client.get(
        f"/api/reports/options",
        headers=_headers(admin_token),
    )
    missing = client.get(
        "/api/reports/timetable-accuracy?timetable_id=not-a-local-timetable",
        headers=_headers(admin_token),
    )

    assert forbidden.status_code == 403
    assert allowed.status_code == 200
    assert missing.status_code == 404
    assert all(
        item["id"] != "not-a-local-timetable"
        for item in allowed.get_json()["timetables"]
    )
