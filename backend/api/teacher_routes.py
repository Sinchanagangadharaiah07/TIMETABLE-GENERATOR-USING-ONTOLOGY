from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt, get_jwt_identity, jwt_required
from datetime import datetime, timedelta

from api.utils import get_current_user, log_audit, require_admin
from extensions import db
from models.db_models import ClassSession, Department, Subject, Teacher, Timetable, UnavailableSlot, User

teacher_bp = Blueprint('teacher', __name__)
teacher_workload_bp = Blueprint('teacher_workload', __name__)


def _can_access_teacher(teacher, current_user):
    return bool(
        current_user
        and (
            current_user.role == 'admin'
            or (current_user.teacher and current_user.teacher.id == teacher.id)
        )
    )


def _serialize_subject(subject):
    return {
        'id': subject.id,
        'name': subject.name,
        'code': subject.code,
        'requires_lab': bool(subject.requires_lab),
        'semester_numbers': sorted({
            section.semester.semester_number
            for section in subject.sections
            if section.semester
        }),
    }


def _serialize_teacher_details(teacher):
    scheduled_sessions = [session for session in teacher.class_sessions if session.is_scheduled]
    return {
        'id': teacher.id,
        'user_id': teacher.user_id,
        'full_name': f'{teacher.user.first_name} {teacher.user.last_name}'.strip(),
        'email': teacher.user.email,
        'department': teacher.department.code if teacher.department else None,
        'department_name': teacher.department.name if teacher.department else None,
        'role': teacher.user.role,
        'subjects': [_serialize_subject(subject) for subject in sorted(teacher.subjects, key=lambda item: item.name)],
        'preferred_subjects': [_serialize_subject(subject) for subject in teacher.subjects if subject.requires_lab] or [
            _serialize_subject(subject) for subject in list(teacher.subjects)[:3]
        ],
        'available_days': ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'],
        'available_time': '09:00-17:00',
        'preferred_slots': [],
        'unavailable_slots': [{
            'id': slot.id,
            'day_of_week': slot.day_of_week,
            'start_time': slot.start_time.strftime('%H:%M') if slot.start_time else None,
            'end_time': slot.end_time.strftime('%H:%M') if slot.end_time else None,
            'reason': slot.reason,
        } for slot in teacher.unavailable_slots],
        'semesters': sorted({
            semester
            for subject in teacher.subjects
            for semester in _serialize_subject(subject)['semester_numbers']
        }),
        'lab_capability': any(subject.requires_lab for subject in teacher.subjects),
        'theory_capability': any(not subject.requires_lab for subject in teacher.subjects),
        'max_classes_per_day': teacher.max_hours_per_day,
        'weekly_workload': teacher.max_hours_per_week,
        'prefers_morning': bool(teacher.prefers_morning),
        'prefers_evening': bool(teacher.prefers_evening),
        'lab_preference': any(subject.requires_lab for subject in teacher.subjects),
        'assigned_sections': sorted({
            session.section.name
            for session in scheduled_sessions
            if session.section
        }),
        'status': 'inactive' if teacher.is_on_leave or not teacher.user.is_active else 'active',
    }


def _serialize_teacher_card(teacher, current_user):
    details = _serialize_teacher_details(teacher)
    return {
        'id': teacher.id,
        'user_id': teacher.user_id,
        'full_name': details['full_name'],
        'employee_id': teacher.employee_id,
        'email': teacher.user.email,
        'phone': teacher.phone,
        'department': details['department'],
        'department_name': details['department_name'],
        'subjects': details['subjects'],
        'semesters': details['semesters'],
        'lab_capability': details['lab_capability'],
        'weekly_workload': details['weekly_workload'],
        'status': details['status'],
        'can_view_timetable': _can_access_teacher(teacher, current_user),
    }


def _serialize_schedule_session(session):
    is_lab = session.subject and getattr(session.subject, 'requires_lab', False)
    start_time = session.time_slot.start_time if session.time_slot else None
    end_time = session.time_slot.end_time if session.time_slot else None
    if is_lab and start_time and end_time:
        duration_slots = max(int(getattr(session, 'duration_slots', 1) or 1), 2)
        slot_minutes = (
            datetime.combine(datetime.min, end_time) - datetime.combine(datetime.min, start_time)
        ).seconds // 60
        end_time = (datetime.combine(datetime.min, start_time) + timedelta(minutes=slot_minutes * duration_slots)).time()
    return {
        'id': session.id,
        'day_of_week': session.day_of_week,
        'subject': session.subject.name if session.subject else None,
        'subject_code': session.subject.code if session.subject else None,
        'semester': session.section.semester.name if session.section and session.section.semester else None,
        'semester_number': session.section.semester.semester_number if session.section and session.section.semester else None,
        'section': session.section.name if session.section else None,
        'room': session.room.room_number if session.room else None,
        'room_type': session.room.room_type if session.room else None,
        'teacher': f'{session.teacher.user.first_name} {session.teacher.user.last_name}'.strip()
        if session.teacher and session.teacher.user else None,
        'secondary_teacher': f'{session.secondary_teacher.user.first_name} {session.secondary_teacher.user.last_name}'.strip()
        if session.secondary_teacher and session.secondary_teacher.user else None,
        'is_lab': bool(is_lab),
        'batch': _batch_label(session),
        'duration_slots': max(int(getattr(session, 'duration_slots', 1) or 1), 2) if is_lab else int(getattr(session, 'duration_slots', 1) or 1),
        'time_slot_display': (
            f"{start_time.strftime('%H:%M')} - {end_time.strftime('%H:%M')}"
            if start_time and end_time else None
        ),
        'start_time': start_time.strftime('%H:%M') if start_time else None,
        'end_time': end_time.strftime('%H:%M') if end_time else None,
    }


def _batch_label(session):
    stored = (getattr(session, 'batch', None) or '').strip().upper()
    if stored:
        return stored
    section_name = (session.section.name if session.section else '') or ''
    upper_name = section_name.upper()
    for label in ('A1', 'A2', 'A3', 'B1', 'B2', 'B3'):
        if label in upper_name:
            return label
    return ''


def _parse_time(value):
    return datetime.strptime(value.strip(), '%H:%M').time()


def _replace_unavailable_slots_from_text(teacher, text):
    if text is None:
        return

    for slot in list(teacher.unavailable_slots):
        db.session.delete(slot)

    valid_days = {'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'}
    for raw_line in str(text).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(maxsplit=2)
        if len(parts) < 2:
            continue
        day = parts[0].capitalize()
        if day not in valid_days or '-' not in parts[1]:
            continue
        start_text, end_text = parts[1].split('-', 1)
        try:
            start_time = _parse_time(start_text)
            end_time = _parse_time(end_text)
        except ValueError:
            continue
        if end_time <= start_time:
            continue
        db.session.add(UnavailableSlot(
            teacher_id=teacher.id,
            day_of_week=day,
            start_time=start_time,
            end_time=end_time,
            reason=parts[2] if len(parts) > 2 else None,
        ))


def _workload_summary(sessions, teacher):
    lab_hours = sum(max(session.get('duration_slots') or 1, 2) for session in sessions if session.get('is_lab'))
    theory_hours = sum(session.get('duration_slots') or 1 for session in sessions if not session.get('is_lab'))
    total_hours = lab_hours + theory_hours
    capacity = teacher.max_hours_per_week or 20
    return {
        'total_classes': len(sessions),
        'lab_hours': lab_hours,
        'theory_hours': theory_hours,
        'free_slots': max(capacity - total_hours, 0),
        'workload_percentage': round((total_hours / capacity) * 100, 1) if capacity else 0,
    }


@teacher_bp.route('', methods=['GET'])
@jwt_required()
def list_teachers():
    institution_id = get_jwt().get('institution_id')
    current_user = get_current_user()
    teachers = Teacher.query.join(Teacher.user).filter(
        User.institution_id == institution_id,
        User.role == 'teacher',
    ).order_by(User.first_name, User.last_name).all()
    return jsonify([_serialize_teacher_card(teacher, current_user) for teacher in teachers]), 200


@teacher_bp.route('/profile', methods=['GET'])
@jwt_required()
def get_profile():
    user = User.query.get(get_jwt_identity())
    if not user or not user.teacher:
        return jsonify({'error': 'Teacher profile not found'}), 404

    teacher = user.teacher
    return jsonify({
        'id': teacher.id,
        'email': user.email,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'employee_id': teacher.employee_id,
        'department_id': teacher.department_id,
        'max_hours_per_day': teacher.max_hours_per_day,
        'max_hours_per_week': teacher.max_hours_per_week,
    }), 200


@teacher_bp.route('/<teacher_id>/details', methods=['GET'])
@jwt_required()
def get_teacher_details(teacher_id):
    current_user = get_current_user()
    teacher = Teacher.query.get(teacher_id)
    institution_id = get_jwt().get('institution_id')
    if not teacher or teacher.user.institution_id != institution_id:
        return jsonify({'error': 'Teacher not found'}), 404
    if not _can_access_teacher(teacher, current_user):
        return jsonify({'error': 'Access denied'}), 403
    return jsonify(_serialize_teacher_details(teacher)), 200


@teacher_bp.route('/<teacher_id>/timetable', methods=['GET'])
@jwt_required()
def get_teacher_timetable(teacher_id):
    current_user = get_current_user()
    teacher = Teacher.query.get(teacher_id)
    institution_id = get_jwt().get('institution_id')
    if not teacher or teacher.user.institution_id != institution_id:
        return jsonify({'error': 'Teacher not found'}), 404
    if not _can_access_teacher(teacher, current_user):
        return jsonify({'error': 'Only administrators or the respective teacher can access this timetable.'}), 403

    semester_id = request.args.get('semester')
    subject_id = request.args.get('subject')
    query = ClassSession.query.join(ClassSession.timetable).filter(
        Timetable.institution_id == institution_id,
        ClassSession.is_scheduled == True,
        db.or_(
            ClassSession.teacher_id == teacher.id,
            ClassSession.secondary_teacher_id == teacher.id,
        ),
    )
    if semester_id:
        query = query.filter(Timetable.semester_id == semester_id)
    if subject_id:
        query = query.filter(ClassSession.subject_id == subject_id)

    raw_sessions = query.all()
    sessions = [_serialize_schedule_session(session) for session in raw_sessions]
    return jsonify({
        'teacher': _serialize_teacher_card(teacher, current_user),
        'summary': _workload_summary(sessions, teacher),
        'sessions': sessions,
    }), 200


@teacher_bp.route('/<teacher_id>/workload', methods=['GET'])
@jwt_required()
def get_teacher_workload(teacher_id):
    current_user = get_current_user()
    teacher = Teacher.query.get(teacher_id)
    institution_id = get_jwt().get('institution_id')
    if not teacher or teacher.user.institution_id != institution_id:
        return jsonify({'error': 'Teacher not found'}), 404
    if not _can_access_teacher(teacher, current_user):
        return jsonify({'error': 'Only administrators or the respective teacher can access this workload.'}), 403
    sessions = ClassSession.query.join(ClassSession.timetable).filter(
        Timetable.institution_id == institution_id,
        ClassSession.is_scheduled == True,
        db.or_(ClassSession.teacher_id == teacher.id, ClassSession.secondary_teacher_id == teacher.id),
    ).all()
    serialized = [_serialize_schedule_session(session) for session in sessions]
    return jsonify(_workload_summary(serialized, teacher)), 200


@teacher_workload_bp.route('', methods=['GET'])
@jwt_required()
def get_teacher_workload_alias():
    teacher_id = request.args.get('teacher_id')
    if not teacher_id:
        return jsonify({'error': 'teacher_id is required'}), 400
    return get_teacher_workload(teacher_id)


@teacher_bp.route('/<teacher_id>/subject-mapping', methods=['PATCH'])
@jwt_required()
@require_admin
def update_subject_mapping(teacher_id):
    institution_id = get_jwt().get('institution_id')
    teacher = Teacher.query.get(teacher_id)
    if not teacher or teacher.user.institution_id != institution_id:
        return jsonify({'error': 'Teacher not found'}), 404

    data = request.get_json() or {}
    subject_ids = data.get('subject_ids')
    if not isinstance(subject_ids, list):
        return jsonify({'error': 'subject_ids must be a list'}), 400

    subjects = Subject.query.filter(
        Subject.id.in_(subject_ids),
        Subject.department_id == teacher.department_id,
    ).all() if subject_ids else []
    teacher.subjects = subjects
    teacher.prefers_morning = bool(data.get('prefers_morning', teacher.prefers_morning))
    teacher.prefers_evening = bool(data.get('prefers_evening', teacher.prefers_evening))
    if data.get('max_classes_per_day') is not None:
        teacher.max_hours_per_day = int(data.get('max_classes_per_day'))
    if data.get('weekly_workload') is not None:
        teacher.max_hours_per_week = int(data.get('weekly_workload'))

    log_audit(
        'teacher.subject_mapping.update',
        'teacher',
        teacher.id,
        f'Updated subject mapping for {teacher.user.email}',
        institution_id=institution_id,
    )
    db.session.commit()
    return jsonify(_serialize_teacher_details(teacher)), 200


@teacher_bp.route('/<teacher_id>/availability', methods=['PATCH'])
@jwt_required()
def update_teacher_availability(teacher_id):
    current_user = get_current_user()
    teacher = Teacher.query.get(teacher_id)
    institution_id = get_jwt().get('institution_id')
    if not teacher or teacher.user.institution_id != institution_id:
        return jsonify({'error': 'Teacher not found'}), 404
    if not _can_access_teacher(teacher, current_user):
        return jsonify({'error': 'Access denied'}), 403

    data = request.get_json() or {}
    if 'prefers_morning' in data:
        teacher.prefers_morning = bool(data.get('prefers_morning'))
    if 'prefers_evening' in data:
        teacher.prefers_evening = bool(data.get('prefers_evening'))
    if 'max_classes_per_day' in data:
        teacher.max_hours_per_day = max(1, min(8, int(data.get('max_classes_per_day') or teacher.max_hours_per_day)))
    if 'weekly_workload' in data:
        teacher.max_hours_per_week = max(1, min(40, int(data.get('weekly_workload') or teacher.max_hours_per_week)))
    if 'unavailable_slots_text' in data:
        _replace_unavailable_slots_from_text(teacher, data.get('unavailable_slots_text'))

    log_audit(
        'teacher.availability.update',
        'teacher',
        teacher.id,
        f'Updated availability for {teacher.user.email}',
        institution_id=institution_id,
    )
    db.session.commit()
    return jsonify(_serialize_teacher_details(teacher)), 200


@teacher_bp.route('/schedule', methods=['GET'])
@jwt_required()
def get_schedule():
    user = User.query.get(get_jwt_identity())
    if not user or not user.teacher:
        return jsonify({'error': 'Teacher profile not found'}), 404

    sessions = ClassSession.query.filter_by(teacher_id=user.teacher.id, is_scheduled=True).all()
    return jsonify([{
        'id': session.id,
        'day_of_week': session.day_of_week,
        'subject': session.subject.name if session.subject else None,
        'section': session.section.name if session.section else None,
        'room': session.room.room_number if session.room else None,
        'time_slot': (
            f"{session.time_slot.start_time.strftime('%H:%M')} - {session.time_slot.end_time.strftime('%H:%M')}"
            if session.time_slot else None
        ),
    } for session in sessions]), 200


@teacher_bp.route('/subjects-catalog', methods=['GET'])
@jwt_required()
def get_subjects_catalog():
    institution_id = get_jwt().get('institution_id')
    department_id = request.args.get('department_id')
    query = Subject.query.join(Subject.department).filter(Department.institution_id == institution_id)
    if department_id:
        query = query.filter(Subject.department_id == department_id)
    subjects = query.order_by(Subject.code, Subject.name).all()
    return jsonify([{
        'id': s.id,
        'code': s.code,
        'name': s.name,
        'department_id': s.department_id,
        'department': s.department.name if s.department else None,
        'requires_lab': bool(s.requires_lab),
        'hours_per_week': s.hours_per_week,
        'theory_hours': getattr(s, 'theory_hours', None),
        'lab_hours': getattr(s, 'lab_hours', None),
        'sections': [{'id': sec.id, 'name': sec.name} for sec in (s.sections or [])],
    } for s in subjects]), 200


@teacher_bp.route('/<teacher_id>', methods=['PATCH'])
@jwt_required()
@require_admin
def update_teacher_profile(teacher_id):
    institution_id = get_jwt().get('institution_id')
    teacher = Teacher.query.get(teacher_id)
    if not teacher or not teacher.user or teacher.user.institution_id != institution_id:
        return jsonify({'error': 'Teacher not found'}), 404

    data = request.get_json() or {}
    user = teacher.user

    # Name update
    if 'full_name' in data and str(data['full_name']).strip():
        parts = str(data['full_name']).strip().split(maxsplit=1)
        user.first_name = parts[0]
        user.last_name = parts[1] if len(parts) > 1 else ''
    if 'first_name' in data and str(data['first_name']).strip():
        user.first_name = str(data['first_name']).strip()
    if 'last_name' in data:
        user.last_name = str(data['last_name'] or '').strip()

    # Email uniqueness check
    if 'email' in data and str(data['email']).strip():
        new_email = str(data['email']).strip().lower()
        dup_email = User.query.filter(
            User.institution_id == institution_id,
            db.func.lower(User.email) == new_email,
            User.id != user.id,
        ).first()
        if dup_email:
            return jsonify({'error': f'Email {new_email} is already in use by another user.'}), 409
        user.email = new_email

    # Employee / Faculty ID uniqueness check
    if 'employee_id' in data and str(data['employee_id']).strip():
        new_emp = str(data['employee_id']).strip()
        dup_emp = Teacher.query.join(Teacher.user).filter(
            User.institution_id == institution_id,
            db.func.lower(Teacher.employee_id) == new_emp.lower(),
            Teacher.id != teacher.id,
        ).first()
        if dup_emp:
            return jsonify({'error': f'Faculty ID {new_emp} is already assigned to another faculty member.'}), 409
        teacher.employee_id = new_emp

    if 'phone' in data:
        teacher.phone = str(data['phone'] or '').strip() or None
    if 'designation' in data:
        teacher.designation = str(data['designation'] or '').strip() or None

    if 'department_id' in data and data['department_id']:
        dept = Department.query.filter_by(id=data['department_id'], institution_id=institution_id).first()
        if not dept:
            return jsonify({'error': 'Selected department not found.'}), 404
        teacher.department_id = dept.id

    if 'status' in data:
        is_active = str(data['status']).strip().lower() == 'active'
        user.is_active = is_active
        teacher.is_on_leave = not is_active
    if 'is_on_leave' in data:
        teacher.is_on_leave = bool(data['is_on_leave'])

    if data.get('weekly_workload') is not None or data.get('max_hours_per_week') is not None:
        raw_week = data.get('weekly_workload') if data.get('weekly_workload') is not None else data.get('max_hours_per_week')
        teacher.max_hours_per_week = max(1, min(40, int(raw_week)))
    if data.get('max_classes_per_day') is not None or data.get('max_hours_per_day') is not None:
        raw_day = data.get('max_classes_per_day') if data.get('max_classes_per_day') is not None else data.get('max_hours_per_day')
        teacher.max_hours_per_day = max(1, min(10, int(raw_day)))

    if 'unavailable_slots_text' in data:
        _replace_unavailable_slots_from_text(teacher, data.get('unavailable_slots_text'))

    lab_capable = data.get('lab_capability')
    if 'subject_ids' in data and isinstance(data['subject_ids'], list):
        dedup_ids = list(dict.fromkeys([sid for sid in data['subject_ids'] if sid]))
        subjects = Subject.query.filter(Subject.id.in_(dedup_ids)).all() if dedup_ids else []
        wrong_dept = [s.code for s in subjects if s.department_id != teacher.department_id]
        if wrong_dept:
            return jsonify({
                'error': f"Subjects {', '.join(wrong_dept)} do not belong to the faculty member's department."
            }), 400
        if lab_capable is False and any(s.requires_lab for s in subjects):
            return jsonify({
                'error': 'Cannot assign laboratory subjects when Lab Capability is set to No.'
            }), 400
        teacher.subjects = subjects

    db.session.flush()

    # Check active timetable clashes & workload after update
    active_sessions = ClassSession.query.join(ClassSession.timetable).filter(
        Timetable.institution_id == institution_id,
        Timetable.is_active == True,
        ClassSession.is_scheduled == True,
        db.or_(ClassSession.teacher_id == teacher.id, ClassSession.secondary_teacher_id == teacher.id),
    ).all()
    slot_seen = set()
    clash_count = 0
    assigned_hours = 0
    for sess in active_sessions:
        assigned_hours += (sess.duration_slots or 1)
        key = (sess.day_of_week, sess.time_slot_id)
        if key in slot_seen:
            clash_count += 1
        else:
            slot_seen.add(key)

    log_audit(
        'teacher.profile.update',
        'teacher',
        teacher.id,
        f'Updated faculty profile for {user.email}',
        institution_id=institution_id,
    )
    db.session.commit()

    details = _serialize_teacher_details(teacher)
    details.update({
        'employee_id': teacher.employee_id,
        'phone': teacher.phone,
        'designation': teacher.designation,
        'department_id': teacher.department_id,
        'validation': {
            'assigned_hours': assigned_hours,
            'max_hours_per_week': teacher.max_hours_per_week,
            'overloaded': bool(teacher.max_hours_per_week and assigned_hours > teacher.max_hours_per_week),
            'clash_count': clash_count,
        },
    })
    return jsonify(details), 200
