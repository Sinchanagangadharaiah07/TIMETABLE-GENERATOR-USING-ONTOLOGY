"""
Constraint-aware timetable generator for academic scheduling.

Fixes:
1. Validates all input data from database (allowing 0-hour activity subjects)
2. Separates theory and lab scheduling logic (supports integrated theory + lab subjects)
3. Schedules ALL lab batches (B1, B2, B3, etc.) in parallel with 2 consecutive slots
4. Enforces break/lunch times strictly (labs never span across breaks)
5. Assigns dedicated home lecture rooms per section & proper lab rooms for labs
6. Respects section-specific faculty mappings and dynamically balances lab/theory teachers
7. Prefetches DB entities into memory (eliminates N+1 queries)
8. Fixes OutputValidator & _format_timetable bugs
"""

import hashlib
import logging
import math
import random
import uuid
from collections import defaultdict
from datetime import datetime, time as datetime_time, timedelta
from typing import Dict, List, Optional, Set, Tuple

from extensions import db
from models.db_models import (
    ClassSession,
    Department,
    Room,
    Section,
    Semester,
    Subject,
    Teacher,
    TimeSlot,
    Timetable,
    WorkbookImportRecord,
)
from ontology.engine import OntologyEngine
from constants import WEEKDAYS, MAX_SCHEDULING_ATTEMPTS
from ml.prediction import SchedulingMLGuide

logger = logging.getLogger(__name__)


# ============================================================================
# BREAK/LUNCH TIME CONSTANTS
# ============================================================================
BREAK_TIMES = {
    'short_break': {
        'start': datetime_time(11, 0),
        'end': datetime_time(11, 20),
        'name': 'Short Break',
    },
    'lunch': {
        'start': datetime_time(13, 20),
        'end': datetime_time(14, 0),
        'name': 'Lunch Break',
    },
}


class ConstraintViolation:
    """Represents a single constraint violation."""

    def __init__(self, violation_type: str, severity: str, message: str, details: Dict = None):
        self.violation_type = violation_type
        self.severity = severity
        self.message = message
        self.details = details or {}

    def __repr__(self):
        return f"<{self.severity.upper()}: {self.violation_type}> {self.message}"


def _filter_atomic_slots(time_slots: List[TimeSlot]) -> List[TimeSlot]:
    """
    Filter active time slots to non-overlapping atomic class periods
    (excluding break/lunch slots and overlapping multi-hour lab meta-slots).
    """
    if not time_slots:
        return []

    def _duration_mins(ts: TimeSlot) -> int:
        if not ts.start_time or not ts.end_time:
            return 60
        delta = datetime.combine(datetime.min, ts.end_time) - datetime.combine(datetime.min, ts.start_time)
        return max(1, int(delta.total_seconds() // 60))

    def _is_break(ts: TimeSlot) -> bool:
        if not ts.start_time or not ts.end_time:
            return False
        for b in BREAK_TIMES.values():
            if ts.start_time < b['end'] and ts.end_time > b['start']:
                return True
        return False

    # Prefer base ~50-65 minute slots; ignore break slots and 120-min composite slots
    non_break = [ts for ts in time_slots if not _is_break(ts)]
    base_slots = [ts for ts in non_break if _duration_mins(ts) <= 75]
    candidates = base_slots if base_slots else non_break
    candidates.sort(key=lambda ts: (ts.start_time, ts.slot_order or 0))

    # Deduplicate overlapping slots (keep earliest/shortest)
    atomic: List[TimeSlot] = []
    for ts in candidates:
        if not atomic:
            atomic.append(ts)
            continue
        prev = atomic[-1]
        if ts.start_time >= prev.end_time:
            atomic.append(ts)
    return atomic


def _expand_occupied_slots(
    start_slot_id: str,
    duration_slots: int,
    slot_index_by_id: Dict[str, int],
    ordered_slots: List[TimeSlot],
) -> List[TimeSlot]:
    """Return the list of atomic TimeSlots occupied by a session."""
    idx = slot_index_by_id.get(start_slot_id)
    if idx is None:
        return []
    count = max(1, int(duration_slots or 1))
    return ordered_slots[idx: idx + count]


class OutputValidator:
    """Validates a complete timetable plan against ALL constraints."""

    def __init__(self, institution_id: str, semester_id: str):
        self.institution_id = institution_id
        self.semester_id = semester_id
        self.violations: List[ConstraintViolation] = []

    def validate(
        self,
        plan: List[Dict],
        class_sessions: List[ClassSession],
        time_slots: List[TimeSlot],
        caches: Optional[Dict] = None,
    ) -> Tuple[bool, List[ConstraintViolation]]:
        """
        Validate complete timetable plan.
        Returns: (is_valid: bool, violations: List[ConstraintViolation])
        """
        self.violations = []

        if not plan or not class_sessions:
            return False, [ConstraintViolation('empty_plan', 'critical', 'No sessions to schedule')]

        caches = caches or {}
        subjects_by_id = caches.get('subjects_by_id') or {
            s.id: s for s in Subject.query.filter(Subject.id.in_({cs.subject_id for cs in class_sessions})).all()
        }
        sections_by_id = caches.get('sections_by_id') or {
            s.id: s for s in Section.query.filter(Section.id.in_({cs.section_id for cs in class_sessions})).all()
        }
        rooms_by_id = caches.get('rooms_by_id') or {
            r.id: r for r in Room.query.filter_by(institution_id=self.institution_id).all()
        }
        teachers_by_id = caches.get('teachers_by_id') or {
            t.id: t
            for t in Teacher.query.join(Teacher.department)
            .filter(Department.institution_id == self.institution_id)
            .all()
        }
        sessions_by_id = {cs.id: cs for cs in class_sessions}
        ordered_slots = _filter_atomic_slots(time_slots) or sorted(
            time_slots, key=lambda ts: (ts.start_time, ts.slot_order or 0)
        )
        slot_index_by_id = {ts.id: i for i, ts in enumerate(ordered_slots)}
        all_slots_by_id = {ts.id: ts for ts in time_slots}

        self._check_session_coverage(plan, class_sessions, subjects_by_id, sections_by_id)
        self._check_subject_frequency(plan, class_sessions, sessions_by_id, subjects_by_id, sections_by_id)
        self._check_lab_constraints(plan, sessions_by_id, subjects_by_id, rooms_by_id)
        self._check_faculty_clashes(plan, sessions_by_id, teachers_by_id, slot_index_by_id, ordered_slots)
        self._check_room_clashes(plan, sessions_by_id, rooms_by_id, slot_index_by_id, ordered_slots)
        self._check_batch_section_clashes(plan, sessions_by_id, sections_by_id, slot_index_by_id, ordered_slots)
        self._check_break_lunch_times(plan, sessions_by_id, slot_index_by_id, ordered_slots, all_slots_by_id)
        self._check_subject_codes(plan, sessions_by_id, subjects_by_id)
        self._check_faculty_assignment(plan, sessions_by_id, subjects_by_id, teachers_by_id)
        self._check_teacher_workload(plan, sessions_by_id, teachers_by_id)

        critical = [v for v in self.violations if v.severity == 'critical']
        return len(critical) == 0, self.violations

    def _check_session_coverage(
        self,
        plan: List[Dict],
        class_sessions: List[ClassSession],
        subjects_by_id: Dict[str, Subject],
        sections_by_id: Dict[str, Section],
    ) -> None:
        scheduled_ids = {p['class_session_id'] for p in plan}
        for session in class_sessions:
            if session.id not in scheduled_ids:
                subject = subjects_by_id.get(session.subject_id)
                section = sections_by_id.get(session.section_id)
                self.violations.append(
                    ConstraintViolation(
                        'unscheduled_session',
                        'critical',
                        f"Subject {subject.code if subject else 'UNKNOWN'} in "
                        f"section {section.name if section else 'UNKNOWN'} not scheduled",
                        {'class_session_id': session.id},
                    )
                )

    def _check_subject_frequency(
        self,
        plan: List[Dict],
        class_sessions: List[ClassSession],
        sessions_by_id: Dict[str, ClassSession],
        subjects_by_id: Dict[str, Subject],
        sections_by_id: Dict[str, Section],
    ) -> None:
        required = defaultdict(int)
        for s in class_sessions:
            required[(s.subject_id, s.section_id)] += (s.duration_slots or 1)

        scheduled = defaultdict(int)
        for placement in plan:
            session = sessions_by_id.get(placement['class_session_id'])
            if not session:
                continue
            scheduled[(session.subject_id, session.section_id)] += (placement.get('subject_hours') or session.duration_slots or 1)

        for key, req_hours in required.items():
            actual = scheduled.get(key, 0)
            if actual < req_hours:
                subject = subjects_by_id.get(key[0])
                section = sections_by_id.get(key[1])
                self.violations.append(
                    ConstraintViolation(
                        'frequency_mismatch',
                        'critical',
                        f"Subject {subject.code if subject else '?'} in {section.name if section else '?'}: "
                        f"required {req_hours}h, scheduled {actual}h",
                    )
                )

    def _check_lab_constraints(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        subjects_by_id: Dict[str, Subject],
        rooms_by_id: Dict[str, Room],
    ) -> None:
        for placement in plan:
            session = sessions_by_id.get(placement['class_session_id'])
            if not session:
                continue
            subject = subjects_by_id.get(session.subject_id)
            is_lab = bool(placement.get('is_lab')) or (session.duration_slots == 2)
            if not is_lab and not (subject and getattr(subject, 'requires_lab', False) and not getattr(subject, 'theory_hours', 0)):
                continue
            if not is_lab:
                continue

            if session.duration_slots != 2:
                self.violations.append(
                    ConstraintViolation(
                        'lab_duration_error',
                        'critical',
                        f"Lab {subject.code if subject else '?'}: has {session.duration_slots}h, need 2h",
                        {'class_session_id': session.id},
                    )
                )
            if not placement.get('batch'):
                self.violations.append(
                    ConstraintViolation(
                        'missing_batch',
                        'critical',
                        f"Lab {subject.code if subject else '?'}: missing batch information",
                        {'class_session_id': session.id},
                    )
                )
            room = rooms_by_id.get(placement.get('room_id'))
            if room and room.room_type != 'lab':
                self.violations.append(
                    ConstraintViolation(
                        'wrong_room_type',
                        'critical',
                        f"Lab {subject.code if subject else '?'} assigned to non-lab room {room.room_number}",
                        {'class_session_id': session.id},
                    )
                )

    def _check_faculty_clashes(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        teachers_by_id: Dict[str, Teacher],
        slot_index_by_id: Dict[str, int],
        ordered_slots: List[TimeSlot],
    ) -> None:
        faculty_slots = set()
        for placement in plan:
            day = placement.get('day')
            time_slot_id = placement.get('time_slot_id')
            session = sessions_by_id.get(placement['class_session_id'])
            duration = session.duration_slots if session else (placement.get('subject_hours') or 1)
            occupied = _expand_occupied_slots(time_slot_id, duration, slot_index_by_id, ordered_slots)
            slot_ids = [ts.id for ts in occupied] if occupied else ([time_slot_id] if time_slot_id else [])

            for field, label in (('teacher_id', ''), ('secondary_teacher_id', ' (secondary)')):
                tid = placement.get(field)
                if not tid or not day:
                    continue
                for sid in slot_ids:
                    key = (tid, day, sid)
                    if key in faculty_slots:
                        teacher = teachers_by_id.get(tid)
                        tname = f"{teacher.user.first_name} {teacher.user.last_name}".strip() if teacher and teacher.user else '?'
                        self.violations.append(
                            ConstraintViolation(
                                'faculty_clash',
                                'critical',
                                f"Faculty {tname}{label} double-booked on {day}",
                                {'class_session_id': placement['class_session_id'], 'teacher_id': tid},
                            )
                        )
                    else:
                        faculty_slots.add(key)

    def _check_room_clashes(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        rooms_by_id: Dict[str, Room],
        slot_index_by_id: Dict[str, int],
        ordered_slots: List[TimeSlot],
    ) -> None:
        room_slots = set()
        for placement in plan:
            room_id = placement.get('room_id')
            day = placement.get('day')
            time_slot_id = placement.get('time_slot_id')
            if not room_id or not day or not time_slot_id:
                continue
            session = sessions_by_id.get(placement['class_session_id'])
            duration = session.duration_slots if session else (placement.get('subject_hours') or 1)
            occupied = _expand_occupied_slots(time_slot_id, duration, slot_index_by_id, ordered_slots)
            slot_ids = [ts.id for ts in occupied] if occupied else [time_slot_id]

            for sid in slot_ids:
                key = (room_id, day, sid)
                if key in room_slots:
                    room = rooms_by_id.get(room_id)
                    self.violations.append(
                        ConstraintViolation(
                            'room_clash',
                            'critical',
                            f"Room {room.room_number if room else '?'} double-booked on {day}",
                            {'class_session_id': placement['class_session_id']},
                        )
                    )
                else:
                    room_slots.add(key)

    def _check_batch_section_clashes(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        sections_by_id: Dict[str, Section],
        slot_index_by_id: Dict[str, int],
        ordered_slots: List[TimeSlot],
    ) -> None:
        # Track full-section bookings and per-batch bookings separately:
        # - Theory (batch == '') conflicts with any theory or batch of same section.
        # - Different batches (B1, B2, B3) of same section MAY run in parallel!
        full_section_slots = set()
        batch_slots = set()
        any_batch_slots = set()

        for placement in plan:
            session = sessions_by_id.get(placement['class_session_id'])
            section_id = placement.get('section_id') or (session.section_id if session else None)
            batch = (placement.get('batch') or '').strip().upper()
            day = placement.get('day')
            time_slot_id = placement.get('time_slot_id')
            if not section_id or not day or not time_slot_id:
                continue

            duration = session.duration_slots if session else (placement.get('subject_hours') or 1)
            occupied = _expand_occupied_slots(time_slot_id, duration, slot_index_by_id, ordered_slots)
            slot_ids = [ts.id for ts in occupied] if occupied else [time_slot_id]
            section = sections_by_id.get(section_id)
            sec_name = section.name if section else '?'

            for sid in slot_ids:
                if not batch:
                    if (section_id, day, sid) in full_section_slots or (section_id, day, sid) in any_batch_slots:
                        self.violations.append(
                            ConstraintViolation(
                                'batch_clash',
                                'critical',
                                f"Section {sec_name} double-scheduled on {day}",
                                {'class_session_id': placement['class_session_id']},
                            )
                        )
                    full_section_slots.add((section_id, day, sid))
                else:
                    if (section_id, day, sid) in full_section_slots or (section_id, batch, day, sid) in batch_slots:
                        self.violations.append(
                            ConstraintViolation(
                                'batch_clash',
                                'critical',
                                f"Section {sec_name} batch {batch} double-scheduled on {day}",
                                {'class_session_id': placement['class_session_id']},
                            )
                        )
                    batch_slots.add((section_id, batch, day, sid))
                    any_batch_slots.add((section_id, day, sid))

    def _check_break_lunch_times(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        slot_index_by_id: Dict[str, int],
        ordered_slots: List[TimeSlot],
        all_slots_by_id: Dict[str, TimeSlot],
    ) -> None:
        for placement in plan:
            time_slot_id = placement.get('time_slot_id')
            if not time_slot_id:
                continue
            session = sessions_by_id.get(placement['class_session_id'])
            duration = session.duration_slots if session else (placement.get('subject_hours') or 1)
            occupied = _expand_occupied_slots(time_slot_id, duration, slot_index_by_id, ordered_slots)
            if not occupied and time_slot_id in all_slots_by_id:
                occupied = [all_slots_by_id[time_slot_id]]
            if not occupied:
                continue

            span_start = occupied[0].start_time
            span_end = occupied[-1].end_time
            for break_info in BREAK_TIMES.values():
                b_start = break_info['start']
                b_end = break_info['end']
                if span_start < b_end and span_end > b_start:
                    self.violations.append(
                        ConstraintViolation(
                            'break_violation',
                            'critical',
                            f"Class scheduled during {break_info['name']} "
                            f"({b_start.strftime('%H:%M')}-{b_end.strftime('%H:%M')})",
                            {'class_session_id': placement['class_session_id']},
                        )
                    )

    def _check_subject_codes(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        subjects_by_id: Dict[str, Subject],
    ) -> None:
        for placement in plan:
            session = sessions_by_id.get(placement['class_session_id'])
            if not session:
                continue
            subject = subjects_by_id.get(session.subject_id)
            if not subject or not subject.code:
                self.violations.append(
                    ConstraintViolation(
                        'missing_subject_code',
                        'critical',
                        f"Subject {subject.name if subject else '?'} has no code",
                    )
                )

    def _check_faculty_assignment(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        subjects_by_id: Dict[str, Subject],
        teachers_by_id: Dict[str, Teacher],
    ) -> None:
        for placement in plan:
            session = sessions_by_id.get(placement['class_session_id'])
            if not session:
                continue
            teacher_id = placement.get('teacher_id')
            if not teacher_id:
                subject = subjects_by_id.get(session.subject_id)
                self.violations.append(
                    ConstraintViolation(
                        'missing_faculty',
                        'critical',
                        f"Subject {subject.code if subject else '?'}: no faculty assigned",
                    )
                )
            elif teacher_id not in teachers_by_id:
                self.violations.append(
                    ConstraintViolation('invalid_faculty', 'critical', f"Invalid faculty ID: {teacher_id}")
                )

    def _check_teacher_workload(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        teachers_by_id: Dict[str, Teacher],
    ) -> None:
        teacher_day_loads = defaultdict(int)
        teacher_week_loads = defaultdict(int)

        for placement in plan:
            session = sessions_by_id.get(placement['class_session_id'])
            if not session:
                continue
            hours = int(placement.get('subject_hours') or session.duration_slots or 1)
            day = placement.get('day')
            teacher_ids = [placement.get('teacher_id')]
            if placement.get('secondary_teacher_id'):
                teacher_ids.append(placement.get('secondary_teacher_id'))

            for tid in teacher_ids:
                if not tid:
                    continue
                teacher = teachers_by_id.get(tid)
                if not teacher:
                    continue
                teacher_week_loads[tid] += hours
                teacher_day_loads[(tid, day)] += hours

                if teacher.max_hours_per_week and teacher_week_loads[tid] > teacher.max_hours_per_week:
                    tname = f"{teacher.user.first_name} {teacher.user.last_name}".strip() if teacher.user else 'Unknown'
                    self.violations.append(
                        ConstraintViolation(
                            'teacher_weekly_workload',
                            'warning',
                            f"Teacher {tname} exceeds weekly workload: {teacher_week_loads[tid]}h > {teacher.max_hours_per_week}h",
                            {'teacher_id': tid, 'hours': teacher_week_loads[tid], 'limit': teacher.max_hours_per_week},
                        )
                    )

                if teacher.max_hours_per_day and teacher_day_loads[(tid, day)] > teacher.max_hours_per_day:
                    tname = f"{teacher.user.first_name} {teacher.user.last_name}".strip() if teacher.user else 'Unknown'
                    self.violations.append(
                        ConstraintViolation(
                            'teacher_daily_workload',
                            'warning',
                            f"Teacher {tname} exceeds daily workload on {day}: {teacher_day_loads[(tid, day)]}h > {teacher.max_hours_per_day}h",
                            {'teacher_id': tid, 'day': day, 'hours': teacher_day_loads[(tid, day)], 'limit': teacher.max_hours_per_day},
                        )
                    )

    def _check_teacher_daily_weekly_cap(self, plan: List[Dict], class_sessions: List[ClassSession]) -> None:
        sessions_by_id = {s.id: s for s in class_sessions}
        teachers_by_id = {
            t.id: t
            for t in Teacher.query.join(Teacher.department)
            .filter(Department.institution_id == self.institution_id)
            .all()
        }
        self._check_teacher_workload(plan, sessions_by_id, teachers_by_id)


class TimetableGenerator:
    """Constraint-guided timetable generator with parallel lab batches & smart room/faculty allotment."""

    def __init__(self, institution_id: str, semester_id: str, owl_file_path: str = None):
        self.institution_id = institution_id
        self.semester_id = semester_id
        self.ontology_engine = OntologyEngine(institution_id, owl_file_path)
        self.day_order = WEEKDAYS
        self.max_attempts = MAX_SCHEDULING_ATTEMPTS
        self.validator = OutputValidator(institution_id, semester_id)
        self.ml_guide = SchedulingMLGuide()
        self._session_teacher_candidates: Dict[str, List[str]] = {}
        self._section_home_rooms: Dict[str, str] = {}

    def generate(self, num_solutions: int = 1) -> List[Dict]:
        """Generate valid timetable(s) with complete validation."""
        semester = Semester.query.get(self.semester_id)
        if not semester:
            raise ValueError('Semester not found')

        logger.info('[CRT] Starting timetable generation for semester=%s', semester.id)

        validation = self._validate_generation_inputs(semester)
        if not validation['valid']:
            raise ValueError('; '.join(validation['errors']))

        all_time_slots = TimeSlot.query.filter_by(
            institution_id=self.institution_id,
            is_active=True,
        ).order_by(TimeSlot.slot_order).all()
        atomic_slots = _filter_atomic_slots(all_time_slots)
        rooms = Room.query.filter_by(institution_id=self.institution_id).order_by(Room.room_number).all()
        teachers = Teacher.query.join(Teacher.department).filter(
            Department.institution_id == self.institution_id
        ).all()

        if not atomic_slots:
            raise ValueError('No usable non-break time slots configured.')
        if not rooms:
            raise ValueError('No rooms configured.')

        external_allocs = self._load_other_active_allocations(atomic_slots)
        self._external_used_rooms = external_allocs[0]
        self._external_used_teachers = external_allocs[1]
        self._external_home_rooms = external_allocs[2]
        self._external_teacher_week_hours = external_allocs[3]
        self._external_teacher_day_hours = external_allocs[4]

        class_sessions = self._prepare_class_sessions(semester, rooms, teachers)
        if not class_sessions:
            raise ValueError('No class sessions prepared for generation.')

        caches = {
            'subjects_by_id': {
                s.id: s for s in Subject.query.filter(Subject.id.in_({cs.subject_id for cs in class_sessions})).all()
            },
            'sections_by_id': {sec.id: sec for sec in semester.sections},
            'rooms_by_id': {r.id: r for r in rooms},
            'teachers_by_id': {t.id: t for t in teachers},
        }

        plan = None
        violations: List[ConstraintViolation] = []
        is_valid = False

        for attempt in range(1, max(3, self.max_attempts) + 1):
            logger.info('[CRT] Generation attempt %d/%d', attempt, max(3, self.max_attempts))
            plan = self._build_timetable_plan(
                class_sessions,
                atomic_slots,
                rooms,
                teachers,
                caches,
                attempt_seed=attempt,
            )
            if not plan:
                logger.warning('[CRT] Attempt %d: Failed to build plan', attempt)
                continue
            is_valid, violations = self.validator.validate(plan, class_sessions, atomic_slots, caches=caches)
            if is_valid:
                logger.info('[CRT] SUCCESS: Generated valid timetable on attempt %d', attempt)
                break
            critical_count = sum(1 for v in violations if v.severity == 'critical')
            logger.warning('[CRT] Attempt %d: %d critical violations found', attempt, critical_count)

        if not is_valid or not plan:
            error_msg = '; '.join([v.message for v in violations[:5]]) or 'No feasible schedule found'
            raise ValueError(f'Failed to generate valid timetable. Constraint violations: {error_msg}')

        # Replace existing timetables for this semester
        old_timetables = Timetable.query.filter_by(
            institution_id=self.institution_id, semester_id=semester.id
        ).all()
        for old in old_timetables:
            db.session.delete(old)
        db.session.flush()

        critical_violations = [v for v in violations if v.severity == 'critical']
        timetable = Timetable(
            id=str(uuid.uuid4()),
            institution_id=self.institution_id,
            semester_id=semester.id,
            name=f'{semester.name} - Solution 1',
            solution_number=1,
            fitness_score=self._compute_fitness(plan, class_sessions),
            constraint_violations=len(critical_violations),
            is_active=True,
        )
        db.session.add(timetable)
        db.session.flush()

        timetable.placements = plan
        timetable._violation_objects = violations

        sessions_by_id = {cs.id: cs for cs in class_sessions}
        for placement in plan:
            session = sessions_by_id.get(placement['class_session_id'])
            if not session:
                continue
            session.timetable_id = timetable.id
            session.day_of_week = placement['day']
            session.time_slot_id = placement['time_slot_id']
            session.room_id = placement['room_id']
            session.teacher_id = placement['teacher_id']
            session.secondary_teacher_id = placement.get('secondary_teacher_id')
            session.batch = placement.get('batch', '')
            session.is_scheduled = True
            db.session.add(session)

        db.session.commit()
        logger.info('[CRT] Successfully saved timetable with %d sessions', len(plan))
        return [self._format_timetable(timetable, caches)]

    def _validate_generation_inputs(self, semester: Semester) -> Dict:
        """Validate prerequisites without rejecting 0-hour activity courses."""
        errors = []
        warnings = []

        if not semester.sections:
            errors.append('No sections found for this semester')
            return {'valid': False, 'errors': errors, 'warnings': warnings}

        all_rooms = Room.query.filter_by(institution_id=self.institution_id).all()
        if not all_rooms:
            errors.append('No rooms configured for this institution')
        lab_rooms = [r for r in all_rooms if r.room_type == 'lab']

        for section in semester.sections:
            if not section.subjects:
                errors.append(f'Section "{section.name}" has no subjects')
                continue
            for subject in section.subjects:
                if not subject.code:
                    errors.append(f'Subject "{subject.name}" has no code')
                total_h = (subject.hours_per_week or 0) + (getattr(subject, 'theory_hours', 0) or 0) + (getattr(subject, 'lab_hours', 0) or 0)
                if total_h <= 0:
                    # 0-hour activity/audit courses (e.g. NSS/PE/Yoga) are allowed and skipped during scheduling
                    continue
                if not subject.teachers:
                    errors.append(f'Subject "{subject.code}" has no teachers')
                if subject.requires_lab and not lab_rooms:
                    errors.append(f'Lab subject "{subject.code}" requires lab rooms, but none are configured')

        time_slots = TimeSlot.query.filter_by(institution_id=self.institution_id, is_active=True).all()
        if not time_slots:
            errors.append('No time slots configured for this institution')
        elif len(time_slots) < 2:
            errors.append('At least 2 time slots required')

        teachers = Teacher.query.join(Teacher.department).filter(
            Department.institution_id == self.institution_id
        ).all()
        if not teachers:
            errors.append('No teachers available for this institution')

        return {'valid': len(errors) == 0, 'errors': errors, 'warnings': warnings}

    def _load_faculty_subject_mappings(self, teachers: List[Teacher]) -> Dict[Tuple[str, str], List[Tuple[str, str]]]:
        """
        Load section-aware faculty->subject mappings from WorkbookImportRecord (faculty_subject).
        Returns {(SUBJECT_CODE, SECTION_NAME_OR_EMPTY): [(teacher_id, role), ...]}.
        """
        teacher_by_code = {}
        teacher_by_name = {}
        for t in teachers:
            if t.employee_id:
                teacher_by_code[t.employee_id.strip().upper()] = t.id
            if t.user:
                full = f"{t.user.first_name or ''} {t.user.last_name or ''}".strip().lower()
                if full:
                    teacher_by_name[full] = t.id

        import json
        mappings: Dict[Tuple[str, str], List[Tuple[str, str]]] = defaultdict(list)
        records = WorkbookImportRecord.query.filter_by(
            institution_id=self.institution_id,
            sheet_name='faculty_subject',
        ).all()

        for rec in records:
            raw_payload = rec.payload
            if isinstance(raw_payload, str):
                try:
                    raw_payload = json.loads(raw_payload)
                except Exception:
                    raw_payload = {}
            payload = (raw_payload or {}).get('values') or raw_payload or {}
            subj_code = str(payload.get('Subject_Code') or payload.get('subject_code') or '').strip().upper()
            if not subj_code:
                continue
            sec_raw = str(payload.get('Section') or payload.get('section') or '').strip().upper()
            role = str(payload.get('Role') or payload.get('role') or '').strip().lower()
            fac_code = str(payload.get('Faculty_ID') or payload.get('Faculty_Code') or payload.get('faculty_id') or payload.get('faculty_code') or '').strip().upper()
            fac_name = str(payload.get('Faculty_Name') or payload.get('faculty_name') or '').strip().lower()

            tid = teacher_by_code.get(fac_code) or teacher_by_name.get(fac_name)
            if tid:
                mappings[(subj_code, sec_raw)].append((tid, role))
        return mappings

    def _load_other_active_allocations(
        self,
        atomic_slots: List[TimeSlot],
    ) -> Tuple[Set[Tuple[str, str, str]], Set[Tuple[str, str, str]], Set[str], Dict[str, int], Dict[Tuple[str, str], int]]:
        """
        Collect room, teacher, home-room, and workload usage from OTHER active timetables
        in the same institution so generating one semester never creates cross-semester clashes.
        """
        used_rooms: Set[Tuple[str, str, str]] = set()
        used_teachers: Set[Tuple[str, str, str]] = set()
        used_home_rooms: Set[str] = set()
        teacher_week_hours: Dict[str, int] = defaultdict(int)
        teacher_day_hours: Dict[Tuple[str, str], int] = defaultdict(int)

        slot_index_by_id = {ts.id: idx for idx, ts in enumerate(atomic_slots)}
        other_timetables = Timetable.query.filter(
            Timetable.institution_id == self.institution_id,
            Timetable.is_active == True,
            Timetable.semester_id != self.semester_id,
        ).all()
        if not other_timetables:
            return used_rooms, used_teachers, used_home_rooms, teacher_week_hours, teacher_day_hours

        tt_ids = [tt.id for tt in other_timetables]
        other_sessions = ClassSession.query.filter(
            ClassSession.timetable_id.in_(tt_ids),
            ClassSession.is_scheduled == True,
        ).all()
        for cs in other_sessions:
            if not cs.day_of_week or not cs.time_slot_id:
                continue
            duration = max(1, int(cs.duration_slots or 1))
            occupied = _expand_occupied_slots(cs.time_slot_id, duration, slot_index_by_id, atomic_slots)
            slot_ids = [ts.id for ts in occupied] if occupied else [cs.time_slot_id]
            if cs.room_id:
                for sid in slot_ids:
                    used_rooms.add((cs.room_id, cs.day_of_week, sid))
                if duration == 1 and not (cs.batch or '').strip():
                    used_home_rooms.add(cs.room_id)
            for tid in (cs.teacher_id, cs.secondary_teacher_id):
                if not tid:
                    continue
                teacher_week_hours[tid] += duration
                teacher_day_hours[(tid, cs.day_of_week)] += duration
                for sid in slot_ids:
                    used_teachers.add((tid, cs.day_of_week, sid))
        return used_rooms, used_teachers, used_home_rooms, teacher_week_hours, teacher_day_hours

    def _assign_home_rooms(
        self,
        sections: List[Section],
        rooms: List[Room],
        already_used_room_ids: Optional[Set[str]] = None,
    ) -> Dict[str, str]:
        """Assign a dedicated home lecture room per section (preferring capacity match and avoiding rooms used by other active semesters)."""
        lecture_rooms = sorted(
            [r for r in rooms if r.room_type != 'lab'],
            key=lambda r: (0 if r.room_type == 'lecture' else 1, r.room_number or ''),
        )
        home_rooms: Dict[str, str] = {}
        if not lecture_rooms:
            return home_rooms

        used_room_ids: Set[str] = set(already_used_room_ids or set())
        for idx, section in enumerate(sorted(sections, key=lambda s: s.name or '')):
            cap_needed = section.student_count or 60
            candidates = [r for r in lecture_rooms if r.id not in used_room_ids and (r.capacity or 0) >= cap_needed]
            if not candidates:
                candidates = [r for r in lecture_rooms if r.id not in used_room_ids]
            if not candidates:
                candidates = [r for r in lecture_rooms if (r.capacity or 0) >= cap_needed] or lecture_rooms
            chosen = candidates[0]
            home_rooms[section.id] = chosen.id
            used_room_ids.add(chosen.id)
        return home_rooms

    def _prepare_class_sessions(
        self,
        semester: Semester,
        rooms: List[Room],
        teachers: List[Teacher],
    ) -> List[ClassSession]:
        """
        Prepare ALL required theory and lab sessions (for ALL batches) from live curriculum.
        Uses section-specific faculty mappings and balances teacher load across sections.
        """
        sessions: List[ClassSession] = []
        self._session_teacher_candidates = {}
        self._section_home_rooms = self._assign_home_rooms(
            list(semester.sections or []),
            rooms,
            already_used_room_ids=getattr(self, '_external_home_rooms', set()),
        )
        faculty_mappings = self._load_faculty_subject_mappings(teachers)
        teacher_assigned_hours: Dict[str, int] = defaultdict(int)

        def _pick_theory_teachers(subject: Subject, section: Section) -> List[str]:
            code = (subject.code or '').strip().upper()
            sec_name = (section.name or '').strip().upper()
            sec_short = sec_name.split('-')[-1].strip() if '-' in sec_name else sec_name

            # 1. Exact section mapping from faculty_subject
            mapped = (
                faculty_mappings.get((code, sec_name), [])
                or faculty_mappings.get((code, sec_short), [])
                or faculty_mappings.get((code, ''), [])
            )
            theory_mapped = [
                tid for tid, role in mapped if role in ('', 'theory', 'primary', 'lecture')
            ]
            pool_ids = [t.id for t in (subject.teachers or [])]
            ordered_ids: List[str] = []
            for tid in theory_mapped:
                if tid not in ordered_ids:
                    ordered_ids.append(tid)

            # 2. Remaining qualified teachers sorted by lowest current load + ML score
            remaining = [tid for tid in pool_ids if tid not in ordered_ids]
            remaining.sort(key=lambda tid: teacher_assigned_hours[tid])
            ordered_ids.extend(remaining)
            return ordered_ids

        def _pick_lab_teachers(subject: Subject, section: Section) -> List[str]:
            code = (subject.code or '').strip().upper()
            sec_name = (section.name or '').strip().upper()
            sec_short = sec_name.split('-')[-1].strip() if '-' in sec_name else sec_name

            mapped = (
                faculty_mappings.get((code, sec_name), [])
                or faculty_mappings.get((code, sec_short), [])
                or faculty_mappings.get((code, ''), [])
            )
            lab_mapped = [tid for tid, role in mapped if role in ('', 'lab', 'primary', 'secondary')]
            pool_ids = [t.id for t in (subject.teachers or [])]
            ordered_ids: List[str] = []
            for tid in lab_mapped + sorted(pool_ids, key=lambda tid: teacher_assigned_hours[tid]):
                if tid not in ordered_ids:
                    ordered_ids.append(tid)
            return ordered_ids

        for section in sorted(semester.sections or [], key=lambda s: s.name or ''):
            batches = sorted([b.batch_code for b in (section.student_batches or []) if b.batch_code])
            if not batches:
                batches = ['B1', 'B2', 'B3']

            for subject in sorted(section.subjects or [], key=lambda s: s.code or ''):
                total_h = (subject.hours_per_week or 0) + (getattr(subject, 'theory_hours', 0) or 0) + (getattr(subject, 'lab_hours', 0) or 0)
                if total_h <= 0 or not subject.teachers:
                    continue

                theory_hours = getattr(subject, 'theory_hours', None)
                if theory_hours is None:
                    theory_hours = 0 if getattr(subject, 'requires_lab', False) else (subject.hours_per_week or 0)
                theory_sessions_needed = max(0, int(theory_hours or 0))

                if theory_sessions_needed > 0:
                    candidates = _pick_theory_teachers(subject, section)
                    primary_tid = candidates[0] if candidates else subject.teachers[0].id
                    teacher_assigned_hours[primary_tid] += theory_sessions_needed
                    for _ in range(theory_sessions_needed):
                        session = ClassSession(
                            id=str(uuid.uuid4()),
                            subject_id=subject.id,
                            section_id=section.id,
                            teacher_id=primary_tid,
                            secondary_teacher_id=None,
                            duration_slots=1,
                            is_scheduled=False,
                            batch=None,
                        )
                        sessions.append(session)
                        self._session_teacher_candidates[session.id] = candidates

                if getattr(subject, 'requires_lab', False):
                    lab_hours = getattr(subject, 'lab_hours', None)
                    if lab_hours is None or lab_hours <= 0:
                        lab_hours = 2
                    labs_per_batch = max(1, math.ceil(int(lab_hours) / 2))
                    lab_candidates = _pick_lab_teachers(subject, section)

                    for batch_idx, batch in enumerate(batches):
                        for _ in range(labs_per_batch):
                            primary_tid = lab_candidates[batch_idx % len(lab_candidates)] if lab_candidates else subject.teachers[0].id
                            secondary_tid = None
                            if len(lab_candidates) > 1:
                                sec_cand = lab_candidates[(batch_idx + 1) % len(lab_candidates)]
                                if sec_cand != primary_tid:
                                    secondary_tid = sec_cand
                            teacher_assigned_hours[primary_tid] += 2
                            session = ClassSession(
                                id=str(uuid.uuid4()),
                                subject_id=subject.id,
                                section_id=section.id,
                                teacher_id=primary_tid,
                                secondary_teacher_id=secondary_tid,
                                duration_slots=2,
                                is_scheduled=False,
                                batch=batch,
                            )
                            sessions.append(session)
                            self._session_teacher_candidates[session.id] = lab_candidates

        logger.info('[CRT] Prepared %d total sessions for semester %s', len(sessions), semester.name)
        return sessions

    def _build_timetable_plan(
        self,
        class_sessions: List[ClassSession],
        time_slots: List[TimeSlot],
        rooms: List[Room],
        teachers: List[Teacher],
        caches: Dict,
        attempt_seed: int = 1,
    ) -> Optional[List[Dict]]:
        """
        Build a valid timetable plan using constraint-guided MRV backtracking:
        - Labs scheduled first (2 consecutive non-break slots, lab rooms only, parallel batches allowed)
        - Theory scheduled into section home rooms (or balanced lecture rooms)
        - Dynamically picks free qualified teachers when primary teacher is busy
        """
        subjects_by_id = caches['subjects_by_id']
        sections_by_id = caches['sections_by_id']
        lecture_rooms = [r for r in rooms if r.room_type != 'lab']
        lab_rooms = [r for r in rooms if r.room_type == 'lab']

        # Precompute non-overlapping 2-slot lab pairs (must be contiguous with no break in between)
        valid_lab_slot_indices = []
        idx = 0
        while idx < len(time_slots) - 1:
            s1, s2 = time_slots[idx], time_slots[idx + 1]
            if s1.end_time == s2.start_time and not self._is_break_time(s1) and not self._is_break_time(s2):
                valid_lab_slot_indices.append(idx)
                idx += 2  # keep lab blocks non-overlapping (e.g. 09-11, 11:20-13:20, 14-16)
            else:
                idx += 1

        valid_theory_slot_indices = [
            idx for idx, s in enumerate(time_slots) if not self._is_break_time(s)
        ]

        # Group lab sessions into parallel batch rounds per section so B1, B2, B3
        # run concurrently in the same 2-hour block (saving 20+ hours/week per section).
        rng = random.Random(attempt_seed * 7919)
        lab_sessions = [cs for cs in class_sessions if cs.duration_slots == 2]
        theory_sessions = [cs for cs in class_sessions if cs.duration_slots != 2]

        # Build parallel lab rounds per section
        labs_by_section_batch: Dict[str, Dict[str, List[ClassSession]]] = defaultdict(lambda: defaultdict(list))
        for cs in lab_sessions:
            labs_by_section_batch[cs.section_id][(cs.batch or '').strip().upper()].append(cs)

        ordered_labs: List[ClassSession] = []
        round_of_session: Dict[str, Tuple[str, int]] = {}
        round_sizes: Dict[Tuple[str, int], int] = defaultdict(int)
        for sec_id in sorted(labs_by_section_batch.keys()):
            batch_map = labs_by_section_batch[sec_id]
            batches = sorted(batch_map.keys())
            for b in batches:
                batch_map[b].sort(key=lambda s: subjects_by_id.get(s.subject_id).code if subjects_by_id.get(s.subject_id) else '')
            max_rounds = max((len(v) for v in batch_map.values()), default=0)
            for r in range(max_rounds):
                for b_idx, b in enumerate(batches):
                    blist = batch_map[b]
                    if not blist:
                        continue
                    # Cyclic shift so B1, B2, B3 take different subjects in the same round
                    pick_idx = (r + b_idx) % len(blist) if r < len(blist) else None
                    if pick_idx is not None:
                        chosen = blist[pick_idx]
                        ordered_labs.append(chosen)
                        round_of_session[chosen.id] = (sec_id, r)
                        round_sizes[(sec_id, r)] += 1

        # Deduplicate in case cyclic pick overlapped (it won't since (r + b_idx) % len is bijective over r)
        seen_lab_ids = set()
        dedup_labs = []
        for cs in ordered_labs:
            if cs.id not in seen_lab_ids:
                seen_lab_ids.add(cs.id)
                dedup_labs.append(cs)
        for cs in lab_sessions:
            if cs.id not in seen_lab_ids:
                dedup_labs.append(cs)

        theory_sessions.sort(
            key=lambda cs: (
                len(self._session_teacher_candidates.get(cs.id) or ([cs.teacher_id] if cs.teacher_id else [])),
                sections_by_id.get(cs.section_id).name if sections_by_id.get(cs.section_id) else '',
                subjects_by_id.get(cs.subject_id).code if subjects_by_id.get(cs.subject_id) else '',
                rng.random() if attempt_seed > 1 else 0.0,
            )
        )
        ordered = dedup_labs + theory_sessions

        placements: List[Dict] = []
        used_rooms: Set[Tuple[str, str, str]] = set(getattr(self, '_external_used_rooms', set()))
        used_teachers: Set[Tuple[str, str, str]] = set(getattr(self, '_external_used_teachers', set()))
        teacher_week_hours: Dict[str, int] = defaultdict(int, getattr(self, '_external_teacher_week_hours', {}))
        teacher_day_hours: Dict[Tuple[str, str], int] = defaultdict(int, getattr(self, '_external_teacher_day_hours', {}))
        teachers_by_id = caches.get('teachers_by_id') or {t.id: t for t in teachers}
        used_full_section: Set[Tuple[str, str, str]] = set()
        used_batch_section: Set[Tuple[str, str, str, str]] = set()
        used_any_batch_section: Set[Tuple[str, str, str]] = set()
        used_lab_subject_slot: Set[Tuple[str, str, str, str]] = set()
        round_slot_choice: Dict[Tuple[str, int], Tuple[str, str]] = {}
        theory_teacher_lock: Dict[Tuple[str, str], str] = {}
        room_usage_count: Dict[str, int] = defaultdict(int)
        section_subject_day_count: Dict[Tuple[str, str, str], int] = defaultdict(int)
        nodes_visited = 0
        max_nodes = 50000

        def _within_limits(tid: str, day: str, add_hours: int) -> bool:
            teacher = teachers_by_id.get(tid)
            if not teacher:
                return True
            if teacher.max_hours_per_week and (teacher_week_hours[tid] + add_hours) > teacher.max_hours_per_week:
                return False
            if teacher.max_hours_per_day and (teacher_day_hours[(tid, day)] + add_hours) > teacher.max_hours_per_day:
                return False
            return True

        def _select_free_teachers(session: ClassSession, day: str, needed_slots: List[TimeSlot], is_lab: bool) -> Optional[Tuple[str, Optional[str]]]:
            if not is_lab and (session.section_id, session.subject_id) in theory_teacher_lock:
                candidates = [theory_teacher_lock[(session.section_id, session.subject_id)]]
            else:
                candidates = self._session_teacher_candidates.get(session.id) or (
                    [session.teacher_id] if session.teacher_id else []
                )
            add_hours = len(needed_slots)
            free_primary = None
            for tid in candidates:
                if not any((tid, day, ts.id) in used_teachers for ts in needed_slots) and _within_limits(tid, day, add_hours):
                    free_primary = tid
                    break
            if not free_primary:
                for tid in candidates:
                    if not any((tid, day, ts.id) in used_teachers for ts in needed_slots):
                        free_primary = tid
                        break
            if not free_primary:
                return None
            return free_primary, None

        def _select_room(session: ClassSession, day: str, needed_slots: List[TimeSlot], is_lab: bool) -> Optional[Room]:
            section = sections_by_id.get(session.section_id)
            sec_students = (section.student_count if section and section.student_count else 60)
            if is_lab:
                num_batches = len(section.student_batches) if section and section.student_batches else 3
                needed_cap = math.ceil(sec_students / max(1, num_batches))
                pool = [r for r in lab_rooms if not any((r.id, day, ts.id) in used_rooms for ts in needed_slots)]
                cap_ok = [r for r in pool if (r.capacity or 0) >= needed_cap]
                candidates = cap_ok if cap_ok else pool
                if not candidates:
                    return None
                return min(candidates, key=lambda r: (room_usage_count[r.id], r.room_number or ''))
            else:
                home_id = self._section_home_rooms.get(session.section_id)
                pool = [r for r in lecture_rooms if not any((r.id, day, ts.id) in used_rooms for ts in needed_slots)]
                cap_ok = [r for r in pool if (r.capacity or 0) >= sec_students]
                candidates = cap_ok if cap_ok else pool
                if not candidates:
                    return None
                for r in candidates:
                    if r.id == home_id:
                        return r
                return min(candidates, key=lambda r: (0 if r.room_type == 'lecture' else 1, room_usage_count[r.id], r.room_number or ''))

        def _section_conflict(session: ClassSession, day: str, needed_slots: List[TimeSlot]) -> bool:
            batch = (session.batch or '').strip().upper()
            for ts in needed_slots:
                if not batch:
                    if (session.section_id, day, ts.id) in used_full_section:
                        return True
                    if (session.section_id, day, ts.id) in used_any_batch_section:
                        return True
                else:
                    if (session.section_id, day, ts.id) in used_full_section:
                        return True
                    if (session.section_id, batch, day, ts.id) in used_batch_section:
                        return True
                    if (session.section_id, session.subject_id, day, ts.id) in used_lab_subject_slot:
                        return True
            return False

        def backtrack(index: int) -> bool:
            nonlocal nodes_visited
            if index >= len(ordered):
                return True
            nodes_visited += 1
            if nodes_visited > max_nodes:
                return False

            session = ordered[index]
            is_lab = session.duration_slots == 2
            batch = (session.batch or '').strip().upper()
            slot_indices = valid_lab_slot_indices if is_lab else valid_theory_slot_indices

            # Build candidate (day, slot_idx) pairs sorted to spread subjects across days
            # and align parallel lab batches on existing lab days/slots for the section
            day_slot_options = []
            round_key = round_of_session.get(session.id)
            preferred_round_slot = round_slot_choice.get(round_key) if round_key else None
            for d_idx, day in enumerate(self.day_order):
                same_day_subj = section_subject_day_count[(session.section_id, session.subject_id, day)]
                for s_idx in slot_indices:
                    needed = [time_slots[s_idx], time_slots[s_idx + 1]] if is_lab else [time_slots[s_idx]]
                    # Strongly prefer the same (day, slot) chosen for this parallel lab round
                    parallel_bonus = 0
                    if preferred_round_slot == (day, needed[0].id):
                        parallel_bonus = -10
                    elif is_lab and (session.section_id, day, needed[0].id) in used_any_batch_section:
                        parallel_bonus = -2
                    day_slot_options.append((parallel_bonus, same_day_subj, (d_idx + attempt_seed) % len(self.day_order), s_idx, day, needed))

            day_slot_options.sort(key=lambda item: (item[0], item[1], item[2], item[3]))

            for _, _, _, _, day, needed_slots in day_slot_options:
                if _section_conflict(session, day, needed_slots):
                    continue

                if is_lab and round_key and round_key not in round_slot_choice:
                    free_lab_count = sum(
                        1 for r in lab_rooms
                        if not any((r.id, day, ts.id) in used_rooms for ts in needed_slots)
                    )
                    if free_lab_count < round_sizes.get(round_key, 1):
                        continue

                teacher_pair = _select_free_teachers(session, day, needed_slots, is_lab)
                if not teacher_pair:
                    continue
                primary_tid, sec_tid = teacher_pair

                room = _select_room(session, day, needed_slots, is_lab)
                if not room:
                    continue

                placement = {
                    'class_session_id': session.id,
                    'section_id': session.section_id,
                    'day': day,
                    'time_slot_id': needed_slots[0].id,
                    'room_id': room.id,
                    'teacher_id': primary_tid,
                    'secondary_teacher_id': sec_tid,
                    'batch': batch,
                    'subject_hours': session.duration_slots or 1,
                    'is_lab': is_lab,
                }

                add_hours = len(needed_slots)
                teacher_week_hours[primary_tid] += add_hours
                teacher_day_hours[(primary_tid, day)] += add_hours
                if sec_tid:
                    teacher_week_hours[sec_tid] += add_hours
                    teacher_day_hours[(sec_tid, day)] += add_hours
                for ts in needed_slots:
                    used_teachers.add((primary_tid, day, ts.id))
                    if sec_tid:
                        used_teachers.add((sec_tid, day, ts.id))
                    used_rooms.add((room.id, day, ts.id))
                    if not batch:
                        used_full_section.add((session.section_id, day, ts.id))
                    else:
                        used_batch_section.add((session.section_id, batch, day, ts.id))
                        used_any_batch_section.add((session.section_id, day, ts.id))
                        used_lab_subject_slot.add((session.section_id, session.subject_id, day, ts.id))
                room_usage_count[room.id] += 1
                section_subject_day_count[(session.section_id, session.subject_id, day)] += 1
                set_round_choice = False
                if round_key and round_key not in round_slot_choice:
                    round_slot_choice[round_key] = (day, needed_slots[0].id)
                    set_round_choice = True
                set_theory_lock = False
                if not is_lab and (session.section_id, session.subject_id) not in theory_teacher_lock:
                    theory_teacher_lock[(session.section_id, session.subject_id)] = primary_tid
                    set_theory_lock = True
                placements.append(placement)

                if backtrack(index + 1):
                    return True

                placements.pop()
                teacher_week_hours[primary_tid] -= add_hours
                teacher_day_hours[(primary_tid, day)] -= add_hours
                if sec_tid:
                    teacher_week_hours[sec_tid] -= add_hours
                    teacher_day_hours[(sec_tid, day)] -= add_hours
                if set_theory_lock:
                    theory_teacher_lock.pop((session.section_id, session.subject_id), None)
                if set_round_choice:
                    round_slot_choice.pop(round_key, None)
                room_usage_count[room.id] -= 1
                section_subject_day_count[(session.section_id, session.subject_id, day)] -= 1
                for ts in needed_slots:
                    used_teachers.discard((primary_tid, day, ts.id))
                    if sec_tid:
                        used_teachers.discard((sec_tid, day, ts.id))
                    used_rooms.discard((room.id, day, ts.id))
                    if not batch:
                        used_full_section.discard((session.section_id, day, ts.id))
                    else:
                        used_batch_section.discard((session.section_id, batch, day, ts.id))
                        used_lab_subject_slot.discard((session.section_id, session.subject_id, day, ts.id))
                        # Recompute any_batch_section for this slot if needed
                        if not any(
                            p['section_id'] == session.section_id and p['batch'] and p['day'] == day and p['time_slot_id'] == ts.id
                            for p in placements
                        ):
                            used_any_batch_section.discard((session.section_id, day, ts.id))

            return False

        if backtrack(0):
            # Post-pass: attach free secondary lab teachers without blocking theory/primary slots
            slot_idx_map = {ts.id: i for i, ts in enumerate(time_slots)}
            for p in placements:
                if not p.get('is_lab'):
                    continue
                s_idx = slot_idx_map.get(p['time_slot_id'])
                if s_idx is None or s_idx + 1 >= len(time_slots):
                    continue
                needed_slots = [time_slots[s_idx], time_slots[s_idx + 1]]
                candidates = self._session_teacher_candidates.get(p['class_session_id']) or []
                for tid in candidates:
                    if (
                        tid != p['teacher_id']
                        and not any((tid, p['day'], ts.id) in used_teachers for ts in needed_slots)
                        and _within_limits(tid, p['day'], len(needed_slots))
                    ):
                        p['secondary_teacher_id'] = tid
                        teacher_week_hours[tid] += len(needed_slots)
                        teacher_day_hours[(tid, p['day'])] += len(needed_slots)
                        for ts in needed_slots:
                            used_teachers.add((tid, p['day'], ts.id))
                        break
            return placements
        return None

    def _is_break_time(self, time_slot: TimeSlot) -> bool:
        """Check if time slot overlaps with break/lunch."""
        if not time_slot or not time_slot.start_time or not time_slot.end_time:
            return False
        for break_info in BREAK_TIMES.values():
            if time_slot.start_time < break_info['end'] and time_slot.end_time > break_info['start']:
                return True
        return False

    def _compute_fitness(self, plan: List[Dict], class_sessions: List[ClassSession]) -> float:
        if not plan or not class_sessions:
            return 0.0
        return round((len(plan) / len(class_sessions)) * 100.0, 2)

    def _format_timetable(self, timetable: Timetable, caches: Optional[Dict] = None) -> Dict:
        """Format timetable object for JSON response."""
        caches = caches or {}
        subjects_by_id = caches.get('subjects_by_id') or {}
        teachers_by_id = caches.get('teachers_by_id') or {}
        rooms_by_id = caches.get('rooms_by_id') or {}
        sections_by_id = caches.get('sections_by_id') or {}
        sessions_by_id = {s.id: s for s in timetable.class_sessions}
        violation_objs = getattr(timetable, '_violation_objects', None) or []

        sessions = []
        for placement in timetable.placements or []:
            session = sessions_by_id.get(placement['class_session_id'])
            if not session:
                continue

            subject = subjects_by_id.get(session.subject_id) or Subject.query.get(session.subject_id)
            teacher = teachers_by_id.get(placement['teacher_id']) or Teacher.query.get(placement['teacher_id'])
            sec_tid = placement.get('secondary_teacher_id')
            secondary_teacher = (teachers_by_id.get(sec_tid) or Teacher.query.get(sec_tid)) if sec_tid else None
            room = rooms_by_id.get(placement['room_id']) or Room.query.get(placement['room_id'])
            section = sections_by_id.get(session.section_id) or Section.query.get(session.section_id)

            violation_details = [
                v.message for v in violation_objs
                if isinstance(v.details, dict) and v.details.get('class_session_id') == session.id
            ]

            sessions.append({
                'id': session.id,
                'subject_code': subject.code if subject else 'UNKNOWN',
                'subject_name': subject.name if subject else 'UNKNOWN',
                'section': section.name if section else 'UNKNOWN',
                'teacher': f"{teacher.user.first_name} {teacher.user.last_name}".strip() if teacher and teacher.user else 'UNKNOWN',
                'secondary_teacher': f"{secondary_teacher.user.first_name} {secondary_teacher.user.last_name}".strip() if secondary_teacher and secondary_teacher.user else None,
                'room': room.room_number if room else 'UNKNOWN',
                'day': placement['day'],
                'time_slot_id': placement['time_slot_id'],
                'batch': placement.get('batch', ''),
                'is_lab': placement.get('is_lab', False),
                'violation_details': violation_details,
            })

        return {
            'timetable_id': timetable.id,
            'semester_id': timetable.semester_id,
            'institution_id': timetable.institution_id,
            'name': timetable.name,
            'solution_number': timetable.solution_number,
            'fitness_score': timetable.fitness_score,
            'constraint_violations': timetable.constraint_violations,
            'sessions': sessions,
        }
