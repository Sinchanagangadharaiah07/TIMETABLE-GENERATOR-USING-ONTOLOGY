from collections import defaultdict
from datetime import date, time
from types import SimpleNamespace

from app import create_app
from api.lab_routes import _batch_label
from extensions import db
from genetic_algorithm.chromosome import Chromosome
from genetic_algorithm.fitness import FitnessEvaluator
from models.db_models import (
    ClassSession,
    Department,
    Institution,
    Room,
    Section,
    Semester,
    StudentBatch,
    Subject,
    Teacher,
    TimeSlot,
    User,
)
from ontology.engine import OntologyEngine
from reports.report_service import get_timetable_accuracy_report
from timetable.generator import TimetableGenerator


def test_lab_api_never_turns_a_plain_section_name_into_a_batch():
    assert _batch_label(SimpleNamespace(batch=None, section=SimpleNamespace(name='A'), id='session-a')) == ''
    assert _batch_label(SimpleNamespace(batch='B2', section=SimpleNamespace(name='A'), id='session-b')) == 'B2'
    assert _batch_label(SimpleNamespace(batch=None, section=SimpleNamespace(name='A1'), id='session-a1')) == 'A1'


def _seed_rvitm_like_semester(app):
    institution = Institution(name='RVITM Test', code='RVITMT', email='admin@rvitm.test')
    db.session.add(institution)
    db.session.flush()

    dept = Department(institution_id=institution.id, name='CSE', code='CSE')
    sem = Semester(
        institution_id=institution.id,
        name='Semester 3',
        semester_number=3,
        start_date=date(2026, 8, 1),
        end_date=date(2026, 12, 31),
        is_active=True,
    )
    db.session.add_all([dept, sem])
    db.session.flush()

    # Standard RVITM time slots + breaks
    slots = [
        TimeSlot(institution_id=institution.id, start_time=time(9, 0), end_time=time(10, 0), duration_minutes=60, slot_order=1, is_active=True),
        TimeSlot(institution_id=institution.id, start_time=time(10, 0), end_time=time(11, 0), duration_minutes=60, slot_order=2, is_active=True),
        TimeSlot(institution_id=institution.id, start_time=time(11, 0), end_time=time(11, 20), duration_minutes=20, slot_order=3, is_active=False),
        TimeSlot(institution_id=institution.id, start_time=time(11, 20), end_time=time(12, 20), duration_minutes=60, slot_order=4, is_active=True),
        TimeSlot(institution_id=institution.id, start_time=time(12, 20), end_time=time(13, 20), duration_minutes=60, slot_order=5, is_active=True),
        TimeSlot(institution_id=institution.id, start_time=time(13, 20), end_time=time(14, 0), duration_minutes=40, slot_order=6, is_active=False),
        TimeSlot(institution_id=institution.id, start_time=time(14, 0), end_time=time(15, 0), duration_minutes=60, slot_order=7, is_active=True),
        TimeSlot(institution_id=institution.id, start_time=time(15, 0), end_time=time(16, 0), duration_minutes=60, slot_order=8, is_active=True),
        TimeSlot(institution_id=institution.id, start_time=time(16, 0), end_time=time(17, 0), duration_minutes=60, slot_order=9, is_active=True),
    ]
    db.session.add_all(slots)

    rooms = [
        Room(institution_id=institution.id, name='L3-15', room_number='L3-15', capacity=60, room_type='lecture'),
        Room(institution_id=institution.id, name='L3-18', room_number='L3-18', capacity=60, room_type='lecture'),
        Room(institution_id=institution.id, name='L1-10', room_number='L1-10', capacity=30, room_type='lab'),
        Room(institution_id=institution.id, name='L2-13', room_number='L2-13', capacity=30, room_type='lab'),
        Room(institution_id=institution.id, name='L4-11', room_number='L4-11', capacity=30, room_type='lab'),
        Room(institution_id=institution.id, name='L5-11', room_number='L5-11', capacity=30, room_type='lab'),
    ]
    db.session.add_all(rooms)

    teachers = []
    for idx in range(1, 13):
        u = User(
            institution_id=institution.id,
            email=f't{idx}@rvitm.test',
            password_hash='x',
            first_name=f'Faculty',
            last_name=f'{idx}',
            role='teacher',
        )
        db.session.add(u)
        db.session.flush()
        t = Teacher(
            user_id=u.id,
            department_id=dept.id,
            employee_id=f'F{idx:03d}',
            max_hours_per_day=6,
            max_hours_per_week=16,
        )
        db.session.add(t)
        teachers.append(t)
    db.session.flush()

    subjects = [
        Subject(department_id=dept.id, code='BCS301', name='Maths', credits=4, theory_hours=4, lab_hours=0, hours_per_week=4, requires_lab=False),
        Subject(department_id=dept.id, code='BCS302', name='DDCO', credits=4, theory_hours=4, lab_hours=2, hours_per_week=6, requires_lab=True),
        Subject(department_id=dept.id, code='BCS303', name='OS', credits=4, theory_hours=4, lab_hours=2, hours_per_week=6, requires_lab=True),
        Subject(department_id=dept.id, code='BCS304', name='DSA', credits=4, theory_hours=4, lab_hours=0, hours_per_week=4, requires_lab=False),
        Subject(department_id=dept.id, code='BCS306A', name='OOP', credits=4, theory_hours=4, lab_hours=2, hours_per_week=6, requires_lab=True),
        Subject(department_id=dept.id, code='BCSL305', name='DSA Lab', credits=1, theory_hours=0, lab_hours=2, hours_per_week=2, requires_lab=True),
        Subject(department_id=dept.id, code='BCS358D', name='DVP Lab', credits=1, theory_hours=0, lab_hours=2, hours_per_week=2, requires_lab=True),
        Subject(department_id=dept.id, code='BCK307', name='SCR', credits=2, theory_hours=2, lab_hours=0, hours_per_week=2, requires_lab=False),
    ]
    db.session.add_all(subjects)
    db.session.flush()

    # Map qualified teachers to each subject
    teachers[0].subjects.extend([subjects[0]])
    teachers[1].subjects.extend([subjects[1], subjects[5]])
    teachers[2].subjects.extend([subjects[1], subjects[6]])
    teachers[3].subjects.extend([subjects[2], subjects[5]])
    teachers[4].subjects.extend([subjects[2], subjects[6]])
    teachers[5].subjects.extend([subjects[3], subjects[5]])
    teachers[6].subjects.extend([subjects[3], subjects[7]])
    teachers[7].subjects.extend([subjects[4], subjects[5]])
    teachers[8].subjects.extend([subjects[4], subjects[6]])
    teachers[9].subjects.extend([subjects[7]])
    teachers[10].subjects.extend([subjects[1], subjects[2]])
    teachers[11].subjects.extend([subjects[4], subjects[6]])

    sections = []
    for sec_name in ('A', 'B'):
        sec = Section(semester_id=sem.id, department_id=dept.id, name=sec_name, student_count=60)
        db.session.add(sec)
        db.session.flush()
        sec.subjects.extend(subjects)
        for b_idx, bcode in enumerate(('B1', 'B2', 'B3'), start=1):
            db.session.add(StudentBatch(
                institution_id=institution.id,
                section_id=sec.id,
                external_id=f'BAT-{sec_name}-{b_idx}',
                batch_code=bcode,
            ))
        sections.append(sec)

    db.session.commit()
    return institution, sem, sections, subjects, teachers, rooms, slots


def test_generator_produces_valid_5day_schedule_with_batch_rotation():
    app = create_app('testing')
    with app.app_context():
        db.drop_all()
        db.create_all()
        institution, sem, sections, subjects, _, _, _ = _seed_rvitm_like_semester(app)

        gen = TimetableGenerator(institution.id, sem.id)
        results = gen.generate(num_solutions=1)
        assert len(results) == 1
        res = results[0]
        assert res['hard_constraint_valid'] is True
        assert res['constraint_violations'] == 0
        assert 0 < res['fitness_score'] <= 100.0

        # Verify section reports cover all 5 days and exact hours
        assert len(res['section_reports']) == 2
        for sec_rep in res['section_reports']:
            assert sec_rep['valid'] is True
            assert sec_rep['missing_days'] == []
            assert set(sec_rep['days_covered']) == {'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'}
            assert len(sec_rep['lab_rooms_used']) >= 3
            for code in ('BCS301', 'BCS302', 'BCS303', 'BCS304', 'BCS306A'):
                assert sec_rep['subjects'][code]['theory_hours'] == 4
            assert sec_rep['subjects']['BCK307']['theory_hours'] == 2

        # Verify batch rotation: in each lab block, multiple distinct lab subjects run in parallel
        lab_blocks = defaultdict(set)
        allocations_by_lab_block = defaultdict(list)
        for s in res['sessions']:
            if s['is_lab']:
                lab_blocks[(s['section'], s['day'], s['time_slot_id'])].add(s['subject_code'])
                allocations_by_lab_block[(s['section'], s['day'], s['time_slot_id'])].append(s)
        assert any(len(subjs) >= 2 for subjs in lab_blocks.values())
        for allocations in allocations_by_lab_block.values():
            if len(allocations) > 1:
                assert len({allocation['room'] for allocation in allocations}) == len(allocations)
                assert len({allocation['teacher'] for allocation in allocations}) == len(allocations)

        # The final hard validator rejects physical room and faculty conflicts,
        # even if a malformed placement bypasses the backtracking allocator.
        scheduled_sessions = ClassSession.query.filter_by(timetable_id=res['id']).all()
        lab_pair = next(
            allocations[:2]
            for allocations in allocations_by_lab_block.values()
            if len(allocations) > 1
        )
        by_id = {session.id: session for session in scheduled_sessions}
        first, second = (by_id[allocation['id']] for allocation in lab_pair)
        invalid_plan = [
            {
                'class_session_id': session.id,
                'section_id': session.section_id,
                'day': session.day_of_week,
                'time_slot_id': session.time_slot_id,
                'room_id': session.room_id,
                'teacher_id': session.teacher_id,
                'secondary_teacher_id': session.secondary_teacher_id,
                'batch': session.batch or '',
                'is_lab': session.duration_slots == 2,
                'subject_hours': session.duration_slots or 1,
            }
            for session in scheduled_sessions
        ]
        invalid_by_id = {placement['class_session_id']: placement for placement in invalid_plan}
        invalid_by_id[second.id]['room_id'] = first.room_id
        invalid_by_id[second.id]['teacher_id'] = first.teacher_id
        valid, violations = gen.validator.validate(
            invalid_plan,
            scheduled_sessions,
            TimeSlot.query.filter_by(institution_id=institution.id, is_active=True)
            .order_by(TimeSlot.slot_order).all(),
        )
        violation_types = {violation.violation_type for violation in violations}
        assert not valid
        assert 'room_clash' in violation_types
        assert 'faculty_clash' in violation_types
        assert 'lab_room_conflict' in violation_types
        assert 'lab_faculty_conflict' in violation_types

        # Verify report_service accuracy report also reports VALID with 0 violations
        accuracy = get_timetable_accuracy_report(institution.id, semester_id=sem.id, timetable_id=res['id'])
        assert accuracy['summary']['validation_status'] == 'VALID'
        assert accuracy['summary']['hard_compliance_pct'] == 100.0
        assert accuracy['violations'] == []


def test_fitness_evaluator_never_scores_100_for_invalid_timetable():
    app = create_app('testing')
    with app.app_context():
        db.drop_all()
        db.create_all()
        institution, sem, sections, subjects, teachers, rooms, slots = _seed_rvitm_like_semester(app)

        gen = TimetableGenerator(institution.id, sem.id)
        sessions = gen._prepare_class_sessions(sem, rooms, teachers)
        ont = OntologyEngine(institution.id)
        evaluator = FitnessEvaluator(ont)

        # Unscheduled chromosome must never score 100%
        chrom = Chromosome(sessions, slots, rooms, teachers, subjects, sections)
        score = evaluator.evaluate(chrom)
        assert chrom.constraints_violated > 0
        assert score < 100.0
