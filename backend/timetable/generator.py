"""
Constraint-aware & Ontology-guided Timetable Generator.

Implements the RVITM academic timetable structure:
1. 5 working days (Monday-Friday), 7 atomic periods (09:00-17:00), strict Short Break (11:00-11:20)
   and Lunch Break (13:20-14:00) enforcement.
2. Subject-diverse parallel batch rotation for labs (e.g., B1/B2/B3 attending different lab
   subjects simultaneously across distinct lab rooms in 2-hour contiguous blocks:
   09:00-11:00, 11:20-13:20, 14:00-16:00).
3. Exact credit-based theory allocation spread across all 5 working days without unnecessary
   consecutive-day repetition or >2 continuous hours/day.
4. Strict faculty subject eligibility (teacher_subject ontology relation), availability,
   daily/weekly workload limits, physical room deduplication, and room capacity/type matching.
5. Hybrid MRV backtracking + Genetic Algorithm optimization + strict OutputValidator +
   per-semester/per-section validation reports.
"""

import json
import logging
import math
import random
import uuid
from collections import defaultdict
from datetime import datetime, time as datetime_time
from typing import Dict, List, Optional, Set, Tuple

from constants import BREAK_TIMES, MAX_SCHEDULING_ATTEMPTS, WEEKDAYS
from extensions import db
from genetic_algorithm.chromosome import Chromosome, _filter_atomic_slots as _ga_filter_atomic_slots
from genetic_algorithm.fitness import FitnessEvaluator
from genetic_algorithm.ga_engine import GeneticAlgorithmEngine
from ml.prediction import SchedulingMLGuide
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
from timetable.requirements import (
    is_project_subject,
    project_daily_theory_limit,
    required_lab_hours,
    required_theory_hours,
)

logger = logging.getLogger(__name__)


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
    """Filter active time slots to deduplicated atomic class periods (excluding break & composite lab slots)."""
    return _ga_filter_atomic_slots(time_slots)


def _expand_occupied_slots(
    start_slot_id: str,
    duration_slots: int,
    slot_index_by_id: Dict[str, int],
    ordered_slots: List[TimeSlot],
) -> List[TimeSlot]:
    """Return the contiguous list of atomic TimeSlots occupied by a session."""
    idx = slot_index_by_id.get(start_slot_id)
    if idx is None:
        return []
    count = max(1, int(duration_slots or 1))
    return ordered_slots[idx: idx + count]


def _deduplicate_physical_rooms(rooms: List[Room]) -> List[Room]:
    """Deduplicate DB room records by physical room_number, preferring lab type if both exist."""
    by_num: Dict[str, Room] = {}
    for room in sorted(
        rooms,
        key=lambda r: (
            0 if (r.room_type or '').strip().lower() == 'lab' else 1,
            r.room_number or '',
            r.id,
        ),
    ):
        num = (room.room_number or '').strip().upper()
        if not num:
            num = room.id
        if num not in by_num:
            by_num[num] = room
    return sorted(by_num.values(), key=lambda r: (r.room_number or '', r.id))


class OutputValidator:
    """Validates a complete timetable plan against ALL hard & soft constraints."""

    def __init__(self, institution_id: str, semester_id: str, ontology_engine: Optional[OntologyEngine] = None):
        self.institution_id = institution_id
        self.semester_id = semester_id
        self.ontology_engine = ontology_engine
        self.violations: List[ConstraintViolation] = []

    def validate(
        self,
        plan: List[Dict],
        class_sessions: List[ClassSession],
        time_slots: List[TimeSlot],
        caches: Optional[Dict] = None,
    ) -> Tuple[bool, List[ConstraintViolation]]:
        """Validate complete timetable plan. Returns (is_valid, violations)."""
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
            time_slots, key=lambda ts: (ts.start_time or datetime_time(0, 0), ts.slot_order or 0)
        )
        slot_index_by_id = {ts.id: i for i, ts in enumerate(ordered_slots)}
        all_slots_by_id = {ts.id: ts for ts in time_slots}

        self._check_session_coverage(plan, class_sessions, subjects_by_id, sections_by_id)
        self._check_subject_frequency(plan, class_sessions, sessions_by_id, subjects_by_id, sections_by_id)
        self._check_lab_constraints(plan, sessions_by_id, subjects_by_id, rooms_by_id, slot_index_by_id, ordered_slots)
        self._check_faculty_clashes(plan, sessions_by_id, teachers_by_id, slot_index_by_id, ordered_slots)
        self._check_room_clashes(plan, sessions_by_id, rooms_by_id, slot_index_by_id, ordered_slots)
        self._check_lab_resource_conflicts(plan, sessions_by_id, rooms_by_id, slot_index_by_id, ordered_slots)
        self._check_batch_section_clashes(plan, sessions_by_id, sections_by_id, slot_index_by_id, ordered_slots)
        self._check_break_lunch_times(plan, sessions_by_id, slot_index_by_id, ordered_slots, all_slots_by_id)
        self._check_subject_codes(plan, sessions_by_id, subjects_by_id)
        self._check_faculty_assignment(plan, sessions_by_id, subjects_by_id, teachers_by_id)
        self._check_consistent_theory_faculty(plan, sessions_by_id, subjects_by_id, sections_by_id)
        self._check_room_capacity(plan, sessions_by_id, subjects_by_id, rooms_by_id, sections_by_id)
        self._check_room_availability(plan, sessions_by_id, rooms_by_id)
        self._check_faculty_availability(plan, sessions_by_id, subjects_by_id, teachers_by_id, slot_index_by_id, ordered_slots)
        self._check_teacher_workload(plan, sessions_by_id, teachers_by_id)
        self._check_working_day_distribution(plan, sections_by_id)
        self._check_subject_continuity(plan, sessions_by_id, subjects_by_id, sections_by_id)
        self._check_external_allocations(plan, sessions_by_id, caches, slot_index_by_id, ordered_slots)

        critical = [v for v in self.violations if v.severity == 'critical']
        return len(critical) == 0, self.violations

    def _check_external_allocations(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        caches: Dict,
        slot_index_by_id: Dict[str, int],
        ordered_slots: List[TimeSlot],
    ) -> None:
        external = caches.get('external_allocations')
        if not external:
            return
        used_rooms, used_teachers, teacher_week_hours, teacher_day_hours, room_numbers = external
        teachers_by_id = caches.get('teachers_by_id') or {}
        week_hours = defaultdict(int, teacher_week_hours)
        day_hours = defaultdict(int, teacher_day_hours)

        for placement in plan:
            session = sessions_by_id.get(placement.get('class_session_id'))
            if not session:
                continue
            day = placement.get('day')
            duration = max(1, int(session.duration_slots or 1))
            occupied = _expand_occupied_slots(
                placement.get('time_slot_id'), duration, slot_index_by_id, ordered_slots
            )
            slot_ids = [slot.id for slot in occupied]
            room = (caches.get('rooms_by_id') or {}).get(placement.get('room_id'))
            room_number = (room.room_number or '').strip().upper() if room else ''

            for slot_id in slot_ids:
                if (placement.get('room_id'), day, slot_id) in used_rooms or (
                    room_number and (room_number, day, slot_id) in room_numbers
                ):
                    self.violations.append(ConstraintViolation(
                        'external_room_clash',
                        'critical',
                        f"Room {room_number or placement.get('room_id')} conflicts with another active timetable on {day}",
                        {'class_session_id': session.id, 'section_id': session.section_id},
                    ))

            for teacher_id in (placement.get('teacher_id'), placement.get('secondary_teacher_id')):
                if not teacher_id:
                    continue
                for slot_id in slot_ids:
                    if (teacher_id, day, slot_id) in used_teachers:
                        teacher = teachers_by_id.get(teacher_id)
                        self.violations.append(ConstraintViolation(
                            'external_faculty_clash',
                            'critical',
                            f"Faculty {teacher.employee_id if teacher else teacher_id} conflicts with another active timetable on {day}",
                            {'class_session_id': session.id, 'teacher_id': teacher_id, 'section_id': session.section_id},
                        ))
                week_hours[teacher_id] += duration
                day_hours[(teacher_id, day)] += duration
                teacher = teachers_by_id.get(teacher_id)
                if teacher and teacher.max_hours_per_week and week_hours[teacher_id] > teacher.max_hours_per_week:
                    self.violations.append(ConstraintViolation(
                        'external_teacher_weekly_workload',
                        'critical',
                        f"Faculty {teacher.employee_id} exceeds weekly workload across active timetables",
                        {'class_session_id': session.id, 'teacher_id': teacher_id},
                    ))
                if teacher and teacher.max_hours_per_day and day_hours[(teacher_id, day)] > teacher.max_hours_per_day:
                    self.violations.append(ConstraintViolation(
                        'external_teacher_daily_workload',
                        'critical',
                        f"Faculty {teacher.employee_id} exceeds daily workload across active timetables on {day}",
                        {'class_session_id': session.id, 'teacher_id': teacher_id},
                    ))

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
                        {'class_session_id': session.id, 'section_id': session.section_id},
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
        theory_hours = defaultdict(int)
        lab_hours_by_batch = defaultdict(int)
        scheduled_session_ids = set()
        for placement in plan:
            session_id = placement.get('class_session_id')
            session = sessions_by_id.get(session_id)
            if not session:
                continue
            scheduled_session_ids.add(session_id)
            duration = max(1, int(session.duration_slots or 1))
            batch = (placement.get('batch') or session.batch or '').strip().upper()
            if batch or duration >= 2 or placement.get('is_lab'):
                lab_hours_by_batch[(session.section_id, session.subject_id, batch)] += duration
            else:
                theory_hours[(session.section_id, session.subject_id)] += duration

        for section_id, section in sections_by_id.items():
            for subject in section.subjects or []:
                try:
                    required_theory = required_theory_hours(subject)
                    required_lab = required_lab_hours(subject)
                except ValueError as exc:
                    self.violations.append(ConstraintViolation(
                        'invalid_subject_hours',
                        'critical',
                        str(exc),
                        {'section_id': section_id, 'subject_id': subject.id},
                    ))
                    continue

                subject_label = subject.code or subject.name
                theory_key = (section_id, subject.id)
                generated_theory = theory_hours[theory_key]
                if generated_theory != required_theory:
                    self.violations.append(ConstraintViolation(
                        'theory_hours_mismatch',
                        'critical',
                        f"{subject_label} in {section.name}: required {required_theory} theory hours, generated {generated_theory}",
                        {
                            'section_id': section_id,
                            'subject_id': subject.id,
                            'required_hours': required_theory,
                            'generated_hours': generated_theory,
                            'missing_hours': max(0, required_theory - generated_theory),
                        },
                    ))

                batches = [
                    (batch.batch_code or '').strip().upper()
                    for batch in (section.student_batches or [])
                    if (batch.batch_code or '').strip()
                ]
                if required_lab and not batches:
                    self.violations.append(ConstraintViolation(
                        'missing_lab_batches',
                        'critical',
                        f"{subject_label} in {section.name}: required lab hours but no student batches are configured",
                        {'section_id': section_id, 'subject_id': subject.id},
                    ))
                for batch in batches:
                    lab_key = (section_id, subject.id, batch)
                    generated_lab = lab_hours_by_batch[lab_key]
                    if generated_lab != required_lab:
                        self.violations.append(ConstraintViolation(
                            'lab_hours_mismatch',
                            'critical',
                            f"{subject_label} in {section.name}, batch {batch}: required {required_lab} lab hours, generated {generated_lab}",
                            {
                                'section_id': section_id,
                                'subject_id': subject.id,
                                'batch': batch,
                                'required_hours': required_lab,
                                'generated_hours': generated_lab,
                                'missing_hours': max(0, required_lab - generated_lab),
                            },
                        ))

        for session in class_sessions:
            if session.id not in scheduled_session_ids:
                continue
            subject = subjects_by_id.get(session.subject_id)
            section = sections_by_id.get(session.section_id)
            if not subject or not section or subject not in (section.subjects or []):
                self.violations.append(ConstraintViolation(
                    'unassigned_subject_session',
                    'critical',
                    f"Scheduled session {session.id} is not part of its section curriculum",
                    {'class_session_id': session.id, 'section_id': session.section_id},
                ))

        for (section_id, subject_id, batch), generated in lab_hours_by_batch.items():
            section = sections_by_id.get(section_id)
            subject = subjects_by_id.get(subject_id)
            if not batch or not section or batch not in {
                (item.batch_code or '').strip().upper() for item in (section.student_batches or [])
            }:
                self.violations.append(ConstraintViolation(
                    'invalid_lab_batch',
                    'critical',
                    f"Lab session for {subject.code if subject else subject_id} has unconfigured batch {batch or '(missing)'}",
                    {'section_id': section_id, 'subject_id': subject_id, 'batch': batch},
                ))
                continue
            if not subject or subject not in (section.subjects or []):
                continue
            try:
                required_lab = required_lab_hours(subject)
            except ValueError:
                continue
            if required_lab == 0 and generated:
                self.violations.append(ConstraintViolation(
                    'excess_lab_hours',
                    'critical',
                    f"{subject.code} in {section.name}, batch {batch}: generated {generated} lab hours but none are required",
                    {'section_id': section_id, 'subject_id': subject_id, 'batch': batch},
                ))

        for (section_id, subject_id), generated in theory_hours.items():
            section = sections_by_id.get(section_id)
            subject = subjects_by_id.get(subject_id)
            if not section or not subject or subject not in (section.subjects or []):
                continue
            try:
                required_theory = required_theory_hours(subject)
            except ValueError:
                continue
            if required_theory == 0 and generated:
                self.violations.append(ConstraintViolation(
                    'excess_theory_hours',
                    'critical',
                    f"{subject.code} in {section.name}: generated {generated} theory hours but none are required",
                    {'section_id': section_id, 'subject_id': subject_id},
                ))

    def _check_lab_constraints(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        subjects_by_id: Dict[str, Subject],
        rooms_by_id: Dict[str, Room],
        slot_index_by_id: Dict[str, int],
        ordered_slots: List[TimeSlot],
    ) -> None:
        for placement in plan:
            session = sessions_by_id.get(placement['class_session_id'])
            if not session:
                continue
            subject = subjects_by_id.get(session.subject_id)
            is_lab = bool(placement.get('is_lab')) or (session.duration_slots == 2)
            if not is_lab:
                room = rooms_by_id.get(placement.get('room_id'))
                if room and (room.room_type or '').lower() == 'lab':
                    self.violations.append(
                        ConstraintViolation(
                            'wrong_room_type',
                            'critical',
                            f"Theory {subject.code if subject else '?'} assigned to lab room {room.room_number}",
                            {'class_session_id': session.id, 'section_id': session.section_id},
                        )
                    )
                continue

            if session.duration_slots != 2:
                self.violations.append(
                    ConstraintViolation(
                        'lab_duration_error',
                        'critical',
                        f"Lab {subject.code if subject else '?'}: has {session.duration_slots}h, need 2h",
                        {'class_session_id': session.id, 'section_id': session.section_id},
                    )
                )
            occupied = _expand_occupied_slots(
                placement.get('time_slot_id'), session.duration_slots or 2, slot_index_by_id, ordered_slots
            )
            if len(occupied) != 2 or occupied[0].end_time != occupied[1].start_time:
                self.violations.append(
                    ConstraintViolation(
                        'lab_non_contiguous',
                        'critical',
                        f"Lab {subject.code if subject else '?'} does not occupy 2 continuous periods",
                        {'class_session_id': session.id, 'section_id': session.section_id},
                    )
                )
            if not (placement.get('batch') or '').strip():
                self.violations.append(
                    ConstraintViolation(
                        'missing_batch',
                        'critical',
                        f"Lab {subject.code if subject else '?'}: missing batch information",
                        {'class_session_id': session.id, 'section_id': session.section_id},
                    )
                )
            room = rooms_by_id.get(placement.get('room_id'))
            if not room or (room.room_type or '').lower() != 'lab':
                self.violations.append(
                    ConstraintViolation(
                        'wrong_room_type',
                        'critical',
                        f"Lab {subject.code if subject else '?'} assigned to non-lab room {room.room_number if room else '?'}",
                        {'class_session_id': session.id, 'section_id': session.section_id},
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
                                {'class_session_id': placement['class_session_id'], 'teacher_id': tid, 'section_id': placement.get('section_id')},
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
        room_num_slots = set()
        for placement in plan:
            room_id = placement.get('room_id')
            day = placement.get('day')
            time_slot_id = placement.get('time_slot_id')
            if not room_id or not day or not time_slot_id:
                continue
            room = rooms_by_id.get(room_id)
            room_num = (room.room_number or '').strip().upper() if room else ''
            session = sessions_by_id.get(placement['class_session_id'])
            duration = session.duration_slots if session else (placement.get('subject_hours') or 1)
            occupied = _expand_occupied_slots(time_slot_id, duration, slot_index_by_id, ordered_slots)
            slot_ids = [ts.id for ts in occupied] if occupied else [time_slot_id]

            for sid in slot_ids:
                key = (room_id, day, sid)
                nkey = (room_num, day, sid) if room_num else None
                if key in room_slots or (nkey and nkey in room_num_slots):
                    self.violations.append(
                        ConstraintViolation(
                            'room_clash',
                            'critical',
                            f"Room {room.room_number if room else '?'} double-booked on {day}",
                            {'class_session_id': placement['class_session_id'], 'section_id': placement.get('section_id')},
                        )
                    )
                else:
                    room_slots.add(key)
                    if nkey:
                        room_num_slots.add(nkey)

    def _check_lab_resource_conflicts(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        rooms_by_id: Dict[str, Room],
        slot_index_by_id: Dict[str, int],
        ordered_slots: List[TimeSlot],
    ) -> None:
        """Report explicit lab-only conflicts for shared physical rooms or faculty."""
        lab_allocations = []
        for placement in plan:
            session = sessions_by_id.get(placement.get('class_session_id'))
            if not session or not (placement.get('is_lab') or (session.duration_slots or 1) >= 2):
                continue
            occupied = _expand_occupied_slots(
                placement.get('time_slot_id'), session.duration_slots or 2, slot_index_by_id, ordered_slots
            )
            lab_allocations.append((placement, session, {slot.id for slot in occupied}))

        for index, (first, first_session, first_slots) in enumerate(lab_allocations):
            first_day = first.get('day')
            first_room = rooms_by_id.get(first.get('room_id'))
            first_room_number = (first_room.room_number or '').strip().upper() if first_room else ''
            first_faculty = {
                teacher_id for teacher_id in (first.get('teacher_id'), first.get('secondary_teacher_id'))
                if teacher_id
            }
            for second, second_session, second_slots in lab_allocations[index + 1:]:
                if first_day != second.get('day') or not first_slots.intersection(second_slots):
                    continue
                second_room = rooms_by_id.get(second.get('room_id'))
                second_room_number = (second_room.room_number or '').strip().upper() if second_room else ''
                second_faculty = {
                    teacher_id for teacher_id in (second.get('teacher_id'), second.get('secondary_teacher_id'))
                    if teacher_id
                }
                same_physical_room = (
                    (first.get('room_id') and first.get('room_id') == second.get('room_id'))
                    or (first_room_number and first_room_number == second_room_number)
                )
                if same_physical_room:
                    room_label = first_room.room_number if first_room else first.get('room_id') or 'unknown'
                    self.violations.append(ConstraintViolation(
                        'lab_room_conflict',
                        'critical',
                        f"Laboratory {room_label} is assigned to simultaneous batches "
                        f"{first.get('batch') or '?'} and {second.get('batch') or '?'} on {first_day}",
                        {
                            'class_session_id': second_session.id,
                            'conflicting_session_id': first_session.id,
                            'room_id': first.get('room_id'),
                            'section_id': second_session.section_id,
                        },
                    ))

                for teacher_id in sorted(first_faculty.intersection(second_faculty)):
                    self.violations.append(ConstraintViolation(
                        'lab_faculty_conflict',
                        'critical',
                        f"Faculty {teacher_id} is assigned to simultaneous lab batches "
                        f"{first.get('batch') or '?'} and {second.get('batch') or '?'} on {first_day}",
                        {
                            'class_session_id': second_session.id,
                            'conflicting_session_id': first_session.id,
                            'teacher_id': teacher_id,
                            'section_id': second_session.section_id,
                        },
                    ))

    def _check_batch_section_clashes(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        sections_by_id: Dict[str, Section],
        slot_index_by_id: Dict[str, int],
        ordered_slots: List[TimeSlot],
    ) -> None:
        # Full-section theory (batch == '') conflicts with BOTH full-section theory AND any batch lab!
        # Distinct batches (B1, B2, B3) of the same section MAY run simultaneously.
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
                                {'class_session_id': placement['class_session_id'], 'section_id': section_id},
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
                                {'class_session_id': placement['class_session_id'], 'section_id': section_id},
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
                            {'class_session_id': placement['class_session_id'], 'section_id': placement.get('section_id')},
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
                        {'section_id': session.section_id},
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
                        {'class_session_id': session.id, 'section_id': session.section_id},
                    )
                )
            elif teacher_id not in teachers_by_id:
                self.violations.append(
                    ConstraintViolation(
                        'invalid_faculty',
                        'critical',
                        f"Invalid faculty ID: {teacher_id}",
                        {'class_session_id': session.id, 'section_id': session.section_id},
                    )
                )

    def _check_consistent_theory_faculty(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        subjects_by_id: Dict[str, Subject],
        sections_by_id: Dict[str, Section],
    ) -> None:
        theory_teachers: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
        for placement in plan:
            if placement.get('is_lab'):
                continue
            session = sessions_by_id.get(placement['class_session_id'])
            if not session or not placement.get('teacher_id'):
                continue
            theory_teachers[(session.section_id, session.subject_id)].add(placement['teacher_id'])
        for (sec_id, subj_id), tids in theory_teachers.items():
            if len(tids) > 1:
                subj = subjects_by_id.get(subj_id)
                sec = sections_by_id.get(sec_id)
                self.violations.append(
                    ConstraintViolation(
                        'inconsistent_theory_faculty',
                        'critical',
                        f"Subject {subj.code if subj else '?'} in {sec.name if sec else '?'} assigned to multiple theory faculty",
                        {'section_id': sec_id, 'subject_id': subj_id},
                    )
                )

    def _check_room_capacity(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        subjects_by_id: Dict[str, Subject],
        rooms_by_id: Dict[str, Room],
        sections_by_id: Dict[str, Section],
    ) -> None:
        for placement in plan:
            session = sessions_by_id.get(placement.get('class_session_id'))
            if not session:
                continue
            room = rooms_by_id.get(placement.get('room_id'))
            section = sections_by_id.get(session.section_id)
            batch = (placement.get('batch') or '').strip()
            required_capacity = section.student_count or 0 if section else 0
            if batch and section:
                batch_count = len(section.student_batches or []) or 3
                required_capacity = math.ceil((section.student_count or 0) / max(1, batch_count))
            if room and section and (room.capacity or 0) < required_capacity:
                subject = subjects_by_id.get(session.subject_id)
                self.violations.append(
                    ConstraintViolation(
                        'room_capacity',
                        'critical',
                        f"Room {room.room_number} capacity {room.capacity} is below required size "
                        f"{required_capacity} for {subject.code if subject else 'subject'}",
                        {'class_session_id': session.id, 'room_id': room.id, 'section_id': session.section_id},
                    )
                )

    def _check_room_availability(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        rooms_by_id: Dict[str, Room],
    ) -> None:
        for placement in plan:
            room = rooms_by_id.get(placement.get('room_id'))
            day = placement.get('day') or ''
            if not room:
                continue
            records = getattr(room, 'available_slots', None) or []
            day_records = [r for r in records if (r.day_of_week or '').lower() == day.lower()]
            if day_records and not any(bool(r.is_available) for r in day_records):
                self.violations.append(
                    ConstraintViolation(
                        'room_unavailable',
                        'critical',
                        f"Room {room.room_number} is unavailable on {day}",
                        {'class_session_id': placement.get('class_session_id'), 'room_id': room.id},
                    )
                )

    def _check_faculty_availability(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        subjects_by_id: Dict[str, Subject],
        teachers_by_id: Dict[str, Teacher],
        slot_index_by_id: Dict[str, int],
        ordered_slots: List[TimeSlot],
    ) -> None:
        for placement in plan:
            session = sessions_by_id.get(placement.get('class_session_id'))
            if not session:
                continue
            subject = subjects_by_id.get(session.subject_id)
            duration = session.duration_slots or 1
            occupied = _expand_occupied_slots(
                placement.get('time_slot_id'), duration, slot_index_by_id, ordered_slots
            )
            occupied = occupied or ([ordered_slots[slot_index_by_id[placement['time_slot_id']]]]
                                    if placement.get('time_slot_id') in slot_index_by_id else [])

            for tid in (placement.get('teacher_id'), placement.get('secondary_teacher_id')):
                if not tid:
                    continue
                teacher = teachers_by_id.get(tid)
                if not teacher:
                    continue
                if getattr(teacher, 'is_on_leave', False):
                    self.violations.append(
                        ConstraintViolation(
                            'faculty_leave',
                            'critical',
                            f"Faculty {teacher.user.first_name if teacher.user else tid} is on leave",
                            {'class_session_id': session.id, 'teacher_id': tid, 'section_id': session.section_id},
                        )
                    )
                if subject and getattr(subject, 'teachers', None):
                    if not any(s.id == subject.id for s in (teacher.subjects or [])):
                        self.violations.append(
                            ConstraintViolation(
                                'faculty_eligibility',
                                'critical',
                                f"Faculty is not eligible to teach {subject.code}",
                                {'class_session_id': session.id, 'teacher_id': tid, 'subject_id': subject.id, 'section_id': session.section_id},
                            )
                        )
                for ts in occupied:
                    for unavailable in (teacher.unavailable_slots or []):
                        if (unavailable.day_of_week or '').lower() == (placement.get('day') or '').lower():
                            if unavailable.start_time < ts.end_time and unavailable.end_time > ts.start_time:
                                self.violations.append(
                                    ConstraintViolation(
                                        'faculty_unavailable',
                                        'critical',
                                        f"Faculty unavailable at {ts.start_time.strftime('%H:%M')}",
                                        {'class_session_id': session.id, 'teacher_id': tid, 'section_id': session.section_id},
                                    )
                                )

    def _check_working_day_distribution(self, plan: List[Dict], sections_by_id: Dict[str, Section]) -> None:
        section_days = defaultdict(set)
        for placement in plan:
            section_id = placement.get('section_id')
            day = placement.get('day')
            if section_id and day in WEEKDAYS:
                section_days[section_id].add(day)

        for section_id, section in sections_by_id.items():
            scheduled_days = section_days.get(section_id, set())
            missing_days = [day for day in WEEKDAYS if day not in scheduled_days]
            if missing_days:
                self.violations.append(
                    ConstraintViolation(
                        'missing_working_day',
                        'critical',
                        f"Section {section.name if section else section_id} has no sessions on: {', '.join(missing_days)}",
                        {'section_id': section_id, 'missing_days': missing_days},
                    )
                )

    def _check_subject_continuity(
        self,
        plan: List[Dict],
        sessions_by_id: Dict[str, ClassSession],
        subjects_by_id: Dict[str, Subject],
        sections_by_id: Dict[str, Section],
    ) -> None:
        section_subject_days = defaultdict(list)
        theory_day_count = defaultdict(int)
        for placement in plan:
            session = sessions_by_id.get(placement.get('class_session_id'))
            if not session:
                continue
            day = placement.get('day')
            is_lab = bool(placement.get('is_lab')) or (session.duration_slots or 1) >= 2
            if not is_lab:
                section_subject_days[(session.section_id, session.subject_id)].append(day)
                theory_day_count[(session.section_id, session.subject_id, day)] += (session.duration_slots or 1)

        for (section_id, subject_id, day), count in theory_day_count.items():
            subj = subjects_by_id.get(subject_id)
            daily_limit = max(2, project_daily_theory_limit(subj)) if is_project_subject(subj) else 2
            if count > daily_limit:
                sec = sections_by_id.get(section_id)
                self.violations.append(
                    ConstraintViolation(
                        'excess_daily_subject_hours',
                        'critical',
                        f"{subj.code if subj else '?'} in {sec.name if sec else '?'} has {count}h on {day} (max {daily_limit}h)",
                        {'section_id': section_id, 'subject_id': subject_id, 'day': day, 'max_hours': daily_limit},
                    )
                )

        day_index = {day: i for i, day in enumerate(WEEKDAYS)}
        for (section_id, subject_id), days in section_subject_days.items():
            unique_days = sorted({d for d in days if d in day_index}, key=day_index.get)
            adj_pairs = sum(
                1 for prev, curr in zip(unique_days, unique_days[1:])
                if day_index[curr] == day_index[prev] + 1
            )
            allowed_adj = 2 if len(days) >= 4 else 0
            if adj_pairs > allowed_adj:
                subj = subjects_by_id.get(subject_id)
                sec = sections_by_id.get(section_id)
                self.violations.append(
                    ConstraintViolation(
                        'consecutive_subject_days',
                        'warning',
                        f"Subject {subj.code if subj else subject_id} in {sec.name if sec else section_id} has unnecessary consecutive-day repetition",
                        {'section_id': section_id, 'subject_id': subject_id},
                    )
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
            teacher_ids = []
            for tid in (placement.get('teacher_id'), placement.get('secondary_teacher_id')):
                if tid and tid not in teacher_ids:
                    teacher_ids.append(tid)

            for tid in teacher_ids:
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
                            'critical',
                            f"Teacher {tname} exceeds weekly workload: {teacher_week_loads[tid]}h > {teacher.max_hours_per_week}h",
                            {'teacher_id': tid, 'hours': teacher_week_loads[tid], 'limit': teacher.max_hours_per_week},
                        )
                    )

                if teacher.max_hours_per_day and teacher_day_loads[(tid, day)] > teacher.max_hours_per_day:
                    tname = f"{teacher.user.first_name} {teacher.user.last_name}".strip() if teacher.user else 'Unknown'
                    self.violations.append(
                        ConstraintViolation(
                            'teacher_daily_workload',
                            'critical',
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
    """Ontology-guided hybrid Backtracking + Genetic Algorithm timetable generator."""

    def __init__(self, institution_id: str, semester_id: str, owl_file_path: str = None):
        self.institution_id = institution_id
        self.semester_id = semester_id
        self.ontology_engine = OntologyEngine(institution_id, owl_file_path)
        self.day_order = list(WEEKDAYS)
        self.max_attempts = MAX_SCHEDULING_ATTEMPTS
        self.validator = OutputValidator(institution_id, semester_id, self.ontology_engine)
        self.fitness_evaluator = FitnessEvaluator(self.ontology_engine)
        self.ml_guide = SchedulingMLGuide()
        self._session_teacher_candidates: Dict[str, List[str]] = {}
        self._section_home_rooms: Dict[str, str] = {}

    def generate(self, num_solutions: int = 1) -> List[Dict]:
        """Generate valid, optimized timetable solution(s) with complete validation reports."""
        num_solutions = max(1, min(int(num_solutions or 1), 5))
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
        raw_rooms = Room.query.filter_by(institution_id=self.institution_id).order_by(Room.room_number).all()
        rooms = _deduplicate_physical_rooms(raw_rooms)
        teachers = Teacher.query.join(Teacher.department).filter(
            Department.institution_id == self.institution_id
        ).all()

        if not atomic_slots:
            raise ValueError('No usable non-break time slots configured.')
        if not rooms:
            raise ValueError('No rooms configured.')

        external_allocs = self._load_other_active_allocations(atomic_slots)
        self._external_used_rooms = external_allocs[0]
        self._external_used_room_numbers = external_allocs[5]
        self._external_used_teachers = external_allocs[1]
        self._external_home_rooms = external_allocs[2]
        self._external_teacher_week_hours = external_allocs[3]
        self._external_teacher_day_hours = external_allocs[4]

        class_sessions = self._prepare_class_sessions(semester, rooms, teachers)
        if not class_sessions:
            raise ValueError('No class sessions prepared for generation.')

        subjects = Subject.query.filter(Subject.id.in_({cs.subject_id for cs in class_sessions})).all()
        caches = {
            'subjects_by_id': {s.id: s for s in subjects},
            'sections_by_id': {sec.id: sec for sec in semester.sections},
            'rooms_by_id': {r.id: r for r in raw_rooms},
            'teachers_by_id': {t.id: t for t in teachers},
            'slots_by_id': {ts.id: ts for ts in atomic_slots},
            'atomic_slots': atomic_slots,
            'external_allocations': (
                external_allocs[0],
                external_allocs[1],
                external_allocs[3],
                external_allocs[4],
                external_allocs[5],
            ),
        }

        # Run ontology-level resource validation
        resource_check = self.ontology_engine.validate_resources(
            class_sessions,
            atomic_slots,
            rooms,
            teachers,
            subjects_by_id=caches['subjects_by_id'],
            sections_by_id=caches['sections_by_id'],
        )
        if not resource_check['valid']:
            raise ValueError('Ontology resource validation failed: ' + '; '.join(resource_check['errors']))

        self._soft_avoid_rooms = set()
        self._soft_avoid_room_numbers = set()

        # Generate diverse valid seed plans via backtracking:
        # Mode 1: Full cross-semester room + teacher clash prevention
        # Mode 2: Cross-semester teacher clash prevention only (when shared lab rooms across all
        #         semesters exceed total institution weekly lab capacity, e.g. 62 > 60 blocks)
        seed_plans: List[List[Dict]] = []
        last_violations: List[ConstraintViolation] = []

        def _collect_seed_plans() -> None:
            for seed in range(1, max(4, num_solutions + 2)):
                candidate_plan = self._build_timetable_plan(
                    class_sessions,
                    atomic_slots,
                    rooms,
                    teachers,
                    caches,
                    attempt_seed=seed,
                )
                if not candidate_plan:
                    continue
                is_valid, violations = self.validator.validate(candidate_plan, class_sessions, atomic_slots, caches=caches)
                if is_valid:
                    seed_plans.append(candidate_plan)
                    if len(seed_plans) >= num_solutions:
                        break
                else:
                    last_violations.extend(violations[:5])

        _collect_seed_plans()

        if seed_plans:
            logger.info('[CRT] Generated %d valid backtracking seed(s) with strict active-timetable constraints', len(seed_plans))
        elif self._external_used_rooms or self._external_used_room_numbers:
            logger.warning(
                '[CRT] Full cross-semester room+teacher blocking exhausted capacity; '
                'retrying with cross-semester teacher clash prevention and soft room avoidance'
            )
            self._soft_avoid_rooms = set(self._external_used_rooms)
            self._soft_avoid_room_numbers = set(self._external_used_room_numbers)
            self._external_used_rooms = set()
            self._external_used_room_numbers = set()
            caches['external_allocations'] = (
                set(),
                external_allocs[1],
                external_allocs[3],
                external_allocs[4],
                set(),
            )
            _collect_seed_plans()
            if seed_plans:
                logger.info('[CRT] Generated %d seed(s) under Mode 2 (strict teacher + soft cross-semester room)', len(seed_plans))
        else:
            logger.warning('[CRT] No valid seed found while enforcing all active-timetable constraints')

        if not seed_plans:
            error_msg = '; '.join([v.message for v in last_violations[:5]]) or 'No feasible schedule found'
            raise ValueError(f'Failed to generate valid timetable. Constraint violations: {error_msg}')

        # Hybrid GA refinement: evolve seeded solutions to optimize 5-day balance, gaps,
        # consecutive-day spread, teacher preferences, and lab room distribution.
        ga_engine = GeneticAlgorithmEngine(
            institution_id=self.institution_id,
            population_size=max(16, len(seed_plans) * 4),
            generations=25,
            mutation_rate=0.25,
            crossover_rate=0.75,
            elite_ratio=0.25,
            ontology_engine=self.ontology_engine,
        )
        ga_engine.initialize(
            class_sessions=class_sessions,
            time_slots=atomic_slots,
            rooms=rooms,
            teachers=teachers,
            seed_plans=seed_plans,
            subjects=subjects,
            sections=list(semester.sections or []),
            teacher_candidates_map=self._session_teacher_candidates,
            section_home_rooms=self._section_home_rooms,
        )
        ga_engine.evolve()
        top_chromosomes = ga_engine.get_top_solutions(count=max(num_solutions, 3), valid_only=True)

        accepted_solutions: List[Tuple[List[Dict], float, List[ConstraintViolation]]] = []
        seen_signatures = set()
        candidate_plans = [c.to_plan() for c in top_chromosomes] + seed_plans
        for cand_plan in candidate_plans:
            is_valid, violations = self.validator.validate(cand_plan, class_sessions, atomic_slots, caches=caches)
            if not is_valid:
                continue
            sig = tuple(sorted(
                (p['class_session_id'], p['day'], p['time_slot_id'], p['room_id'], p['teacher_id'])
                for p in cand_plan
            ))
            if sig in seen_signatures:
                continue
            seen_signatures.add(sig)
            score = self._compute_fitness(cand_plan, class_sessions, caches=caches)
            accepted_solutions.append((cand_plan, score, violations))

        accepted_solutions.sort(key=lambda item: item[1], reverse=True)
        accepted_solutions = accepted_solutions[:num_solutions]

        if not accepted_solutions:
            error_msg = '; '.join([v.message for v in last_violations[:5]]) or 'No valid schedule passed verification'
            raise ValueError(f'Failed to generate valid timetable. Constraint violations: {error_msg}')

        # Replace existing timetables for this semester
        old_timetables = Timetable.query.filter_by(
            institution_id=self.institution_id, semester_id=semester.id
        ).all()
        for old in old_timetables:
            db.session.delete(old)
        db.session.flush()

        formatted_results: List[Dict] = []
        sessions_template_by_id = {cs.id: cs for cs in class_sessions}

        for sol_idx, (sol_plan, sol_score, sol_violations) in enumerate(accepted_solutions, start=1):
            critical_violations = [v for v in sol_violations if v.severity == 'critical']
            timetable = Timetable(
                id=str(uuid.uuid4()),
                institution_id=self.institution_id,
                semester_id=semester.id,
                name=f'{semester.name} - Solution {sol_idx}',
                solution_number=sol_idx,
                fitness_score=sol_score,
                constraint_violations=len(critical_violations),
                is_active=(sol_idx == 1),
            )
            db.session.add(timetable)
            db.session.flush()

            timetable.placements = sol_plan
            timetable._violation_objects = sol_violations

            for placement in sol_plan:
                tmpl = sessions_template_by_id.get(placement['class_session_id'])
                if not tmpl:
                    continue
                if sol_idx == 1:
                    session = tmpl
                else:
                    session = ClassSession(
                        id=str(uuid.uuid4()),
                        subject_id=tmpl.subject_id,
                        section_id=tmpl.section_id,
                        duration_slots=tmpl.duration_slots,
                    )
                session.timetable_id = timetable.id
                session.day_of_week = placement['day']
                session.time_slot_id = placement['time_slot_id']
                session.room_id = placement['room_id']
                session.teacher_id = placement['teacher_id']
                session.secondary_teacher_id = placement.get('secondary_teacher_id')
                session.batch = placement.get('batch', '')
                session.is_scheduled = True
                db.session.add(session)

            db.session.flush()
            formatted_results.append(self._format_timetable(timetable, caches))

        db.session.commit()
        logger.info('[CRT] Successfully saved %d valid timetable solution(s) for %s', len(formatted_results), semester.name)
        return formatted_results

    def _validate_generation_inputs(self, semester: Semester) -> Dict:
        """Validate prerequisites strictly against DB ontology & resources."""
        errors = []
        warnings = []

        if not semester.sections:
            errors.append('No sections found for this semester')
            return {'valid': False, 'errors': errors, 'warnings': warnings}

        all_rooms = Room.query.filter_by(institution_id=self.institution_id).all()
        if not all_rooms:
            errors.append('No rooms configured for this institution')
        lab_rooms = [r for r in all_rooms if (r.room_type or '').lower() == 'lab']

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

        faculty_mappings = self._load_faculty_subject_mappings(teachers)
        for section in semester.sections:
            if not section.subjects:
                errors.append(f'Section "{section.name}" has no subjects')
                continue
            for subject in section.subjects:
                if not subject.code:
                    errors.append(f'Subject "{subject.name}" has no code')
                try:
                    theory_hours = required_theory_hours(subject)
                    lab_hours = required_lab_hours(subject)
                except ValueError as exc:
                    errors.append(str(exc))
                    continue
                if subject.requires_lab and not is_project_subject(subject) and getattr(subject, 'lab_hours', None) is None:
                    errors.append(f'Lab subject "{subject.code}" has no configured lab hours')
                if lab_hours % 2:
                    errors.append(f'Lab subject "{subject.code}" must have an even number of hours for 2-hour sessions')
                if lab_hours and not subject.requires_lab:
                    errors.append(f'Subject "{subject.code}" has lab hours but is not marked as a lab subject')
                if theory_hours == 0 and lab_hours == 0:
                    continue
                if lab_hours and not lab_rooms:
                    errors.append(f'Lab subject "{subject.code}" requires lab rooms, but none are configured')
                if lab_hours and not section.student_batches:
                    errors.append(f'Section "{section.name}" has lab subjects but no student batches')

                if subject.teachers:
                    qualified_ids = {t.id for t in subject.teachers}
                else:
                    code = (subject.code or '').strip().upper()
                    sec_name = (section.name or '').strip().upper()
                    sec_short = sec_name.split('-')[-1].strip() if '-' in sec_name else sec_name
                    mapped = (
                        faculty_mappings.get((code, sec_name), [])
                        or faculty_mappings.get((code, sec_short), [])
                        or faculty_mappings.get((code, ''), [])
                    )
                    qualified_ids = {tid for tid, _ in mapped}
                if not qualified_ids and is_project_subject(subject):
                    # The supplied reference timetable marks project supervision as "All faculty".
                    qualified_ids = {
                        teacher.id for teacher in teachers
                        if teacher.department_id == section.department_id
                        and not getattr(teacher, 'is_on_leave', False)
                    }
                if not qualified_ids:
                    errors.append(f'Subject "{subject.code}" has no teachers')

        return {'valid': len(errors) == 0, 'errors': errors, 'warnings': warnings}

    def _load_faculty_subject_mappings(self, teachers: List[Teacher]) -> Dict[Tuple[str, str], List[Tuple[str, str]]]:
        """Load section/role preferences from WorkbookImportRecord (faculty_subject)."""
        teacher_by_code = {}
        teacher_by_name = {}
        for t in teachers:
            if t.employee_id:
                teacher_by_code[t.employee_id.strip().upper()] = t.id
            if t.user:
                full = f"{t.user.first_name or ''} {t.user.last_name or ''}".strip().lower()
                if full:
                    teacher_by_name[full] = t.id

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
    ) -> Tuple[Set[Tuple[str, str, str]], Set[Tuple[str, str, str]], Set[str], Dict[str, int], Dict[Tuple[str, str], int], Set[Tuple[str, str, str]]]:
        """Collect room, physical-room, teacher, home-room, and workload usage from OTHER active timetables."""
        used_rooms: Set[Tuple[str, str, str]] = set()
        used_room_numbers: Set[Tuple[str, str, str]] = set()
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
            return used_rooms, used_teachers, used_home_rooms, teacher_week_hours, teacher_day_hours, used_room_numbers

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
                room_num = (cs.room.room_number or '').strip().upper() if cs.room else ''
                for sid in slot_ids:
                    used_rooms.add((cs.room_id, cs.day_of_week, sid))
                    if room_num:
                        used_room_numbers.add((room_num, cs.day_of_week, sid))
                if duration == 1 and not (cs.batch or '').strip():
                    used_home_rooms.add(cs.room_id)
            for tid in (cs.teacher_id, cs.secondary_teacher_id):
                if not tid:
                    continue
                teacher_week_hours[tid] += duration
                teacher_day_hours[(tid, cs.day_of_week)] += duration
                for sid in slot_ids:
                    used_teachers.add((tid, cs.day_of_week, sid))
        return used_rooms, used_teachers, used_home_rooms, teacher_week_hours, teacher_day_hours, used_room_numbers

    def _assign_home_rooms(
        self,
        sections: List[Section],
        rooms: List[Room],
        already_used_room_ids: Optional[Set[str]] = None,
    ) -> Dict[str, str]:
        """Assign a dedicated home lecture room per section (matching capacity & avoiding used rooms)."""
        lecture_rooms = sorted(
            [r for r in rooms if (r.room_type or '').lower() != 'lab'],
            key=lambda r: (0 if (r.room_type or '').lower() == 'lecture' else 1, r.room_number or ''),
        )
        home_rooms: Dict[str, str] = {}
        if not lecture_rooms:
            return home_rooms

        used_room_ids: Set[str] = set(already_used_room_ids or set())
        for section in sorted(sections, key=lambda s: s.name or ''):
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
        """Prepare ALL required theory and lab sessions (for ALL batches) strictly respecting ontology eligibility."""
        sessions: List[ClassSession] = []
        self._session_teacher_candidates = {}
        self._section_home_rooms = self._assign_home_rooms(
            list(semester.sections or []),
            rooms,
            already_used_room_ids=getattr(self, '_external_home_rooms', set()),
        )
        faculty_mappings = self._load_faculty_subject_mappings(teachers)
        teacher_assigned_hours: Dict[str, int] = defaultdict(int, getattr(self, '_external_teacher_week_hours', {}))

        def _eligible_pool(subject: Subject, section: Section) -> Tuple[List[str], List[Tuple[str, str]]]:
            code = (subject.code or '').strip().upper()
            sec_name = (section.name or '').strip().upper()
            sec_short = sec_name.split('-')[-1].strip() if '-' in sec_name else sec_name
            mapped = (
                faculty_mappings.get((code, sec_name), [])
                or faculty_mappings.get((code, sec_short), [])
                or faculty_mappings.get((code, ''), [])
            )
            # Authoritative pool is subject.teachers (teacher_subject ontology relation).
            # Only fall back to WorkbookImportRecord when subject.teachers is empty.
            if subject.teachers:
                pool_ids = [t.id for t in subject.teachers]
            else:
                pool_ids = list(dict.fromkeys(tid for tid, _ in mapped))
            if not pool_ids and is_project_subject(subject):
                # Project supervision is assigned from the department's faculty pool.
                pool_ids = [
                    teacher.id for teacher in teachers
                    if teacher.department_id == section.department_id
                    and not getattr(teacher, 'is_on_leave', False)
                ]
            return pool_ids, mapped

        def _pick_theory_teachers(subject: Subject, section: Section) -> List[str]:
            pool_ids, mapped = _eligible_pool(subject, section)
            pool_set = set(pool_ids)
            theory_mapped = [
                tid for tid, role in mapped
                if tid in pool_set and role in ('', 'theory', 'primary', 'lecture')
            ]
            # Sort mapped and remaining by lowest current assigned hours so workload stays balanced
            theory_mapped_unique = list(dict.fromkeys(theory_mapped))
            theory_mapped_unique.sort(key=lambda tid: teacher_assigned_hours[tid])
            remaining = [tid for tid in pool_ids if tid not in set(theory_mapped_unique)]
            remaining.sort(key=lambda tid: teacher_assigned_hours[tid])
            return theory_mapped_unique + remaining

        def _pick_lab_teachers(subject: Subject, section: Section) -> List[str]:
            pool_ids, mapped = _eligible_pool(subject, section)
            pool_set = set(pool_ids)
            lab_mapped = [
                tid for tid, role in mapped
                if tid in pool_set and role in ('', 'lab', 'primary', 'secondary')
            ]
            lab_mapped_unique = list(dict.fromkeys(lab_mapped))
            lab_mapped_unique.sort(key=lambda tid: teacher_assigned_hours[tid])
            remaining = [tid for tid in pool_ids if tid not in set(lab_mapped_unique)]
            remaining.sort(key=lambda tid: teacher_assigned_hours[tid])
            return lab_mapped_unique + remaining

        for section in sorted(semester.sections or [], key=lambda s: s.name or ''):
            batches = sorted([b.batch_code for b in (section.student_batches or []) if b.batch_code])

            for subject in sorted(section.subjects or [], key=lambda s: s.code or ''):
                theory_sessions_needed = required_theory_hours(subject)
                lab_hours = required_lab_hours(subject)
                if theory_sessions_needed <= 0 and lab_hours <= 0:
                    continue

                if theory_sessions_needed > 0:
                    candidates = _pick_theory_teachers(subject, section)
                    if not candidates:
                        continue
                    primary_tid = candidates[0]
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

                if lab_hours > 0:
                    labs_per_batch = lab_hours // 2
                    lab_candidates = _pick_lab_teachers(subject, section)
                    if not lab_candidates:
                        continue

                    for batch_idx, batch in enumerate(batches):
                        for _ in range(labs_per_batch):
                            primary_tid = lab_candidates[batch_idx % len(lab_candidates)]
                            teacher_assigned_hours[primary_tid] += 2
                            session = ClassSession(
                                id=str(uuid.uuid4()),
                                subject_id=subject.id,
                                section_id=section.id,
                                teacher_id=primary_tid,
                                secondary_teacher_id=None,
                                duration_slots=2,
                                is_scheduled=False,
                                batch=batch,
                            )
                            sessions.append(session)
                            self._session_teacher_candidates[session.id] = lab_candidates

        logger.info('[CRT] Prepared %d total sessions for semester %s', len(sessions), semester.name)
        return sessions

    def _build_lab_rounds(
        self,
        lab_sessions: List[ClassSession],
        sections_by_id: Dict[str, Section],
        subjects_by_id: Dict[str, Subject],
        lab_rooms: List[Room],
    ) -> List[List[ClassSession]]:
        """
        Group lab sessions into parallel batch rotation rounds following the RVITM pattern:
        batches B1, B2, B3 attend DIFFERENT lab subjects simultaneously in each 2-hour block.
        """
        by_section_batch: Dict[str, Dict[str, List[ClassSession]]] = defaultdict(lambda: defaultdict(list))
        for cs in lab_sessions:
            by_section_batch[cs.section_id][(cs.batch or '').strip().upper()].append(cs)

        all_rounds: List[List[ClassSession]] = []
        for sec_id in sorted(by_section_batch.keys(), key=lambda sid: sections_by_id.get(sid).name if sections_by_id.get(sid) else ''):
            batch_map = by_section_batch[sec_id]
            batches = sorted(batch_map.keys())
            for b in batches:
                batch_map[b].sort(key=lambda s: subjects_by_id.get(s.subject_id).code if subjects_by_id.get(s.subject_id) else '')

            max_rounds = max((len(v) for v in batch_map.values()), default=0)
            for r in range(max_rounds):
                raw_round: List[ClassSession] = []
                for b_idx, b in enumerate(batches):
                    blist = batch_map[b]
                    if r >= len(blist):
                        continue
                    # Cyclic shift rotates subjects across batches (B1/B2/B3 take different labs in same round)
                    pick_idx = (r + b_idx) % len(blist)
                    raw_round.append(blist[pick_idx])

                # Check if teacher pool & lab room count can support all sessions in raw_round simultaneously
                # Group by subject_id within raw_round to ensure each subject has enough distinct teachers
                by_subj: Dict[str, List[ClassSession]] = defaultdict(list)
                for cs in raw_round:
                    by_subj[cs.subject_id].append(cs)

                can_run_together = len(raw_round) <= len(lab_rooms)
                if can_run_together:
                    for subj_sessions in by_subj.values():
                        distinct_t = set()
                        for cs in subj_sessions:
                            distinct_t.update(self._session_teacher_candidates.get(cs.id) or [])
                        if len(distinct_t) < len(subj_sessions):
                            can_run_together = False
                            break

                if can_run_together:
                    all_rounds.append(raw_round)
                else:
                    # Split into smaller conflict-free parallel sub-rounds
                    remaining = list(raw_round)
                    while remaining:
                        sub: List[ClassSession] = []
                        used_subj_counts: Dict[str, int] = defaultdict(int)
                        leftover: List[ClassSession] = []
                        for cs in remaining:
                            distinct_t = len(set(self._session_teacher_candidates.get(cs.id) or []))
                            if len(sub) < len(lab_rooms) and used_subj_counts[cs.subject_id] < max(1, distinct_t):
                                sub.append(cs)
                                used_subj_counts[cs.subject_id] += 1
                            else:
                                leftover.append(cs)
                        if sub:
                            all_rounds.append(sub)
                        remaining = leftover

        # MRV order: sections with more rounds and tighter teacher pools first
        def _round_priority(rnd: List[ClassSession]) -> Tuple[int, int, str]:
            min_t = min(len(self._session_teacher_candidates.get(cs.id) or []) for cs in rnd)
            sec = sections_by_id.get(rnd[0].section_id)
            return (-len(rnd), min_t, sec.name if sec else '')

        all_rounds.sort(key=_round_priority)
        return all_rounds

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
        Build a valid timetable plan using two-stage MRV backtracking:
        1. Place RVITM parallel lab batch rounds across 2-hour non-break blocks.
        2. Place theory sessions across all 5 working days with MRV backtracking.
        """
        subjects_by_id = caches['subjects_by_id']
        sections_by_id = caches['sections_by_id']
        teachers_by_id = caches.get('teachers_by_id') or {t.id: t for t in teachers}
        lecture_rooms = [r for r in rooms if (r.room_type or '').lower() != 'lab']
        lab_rooms = [r for r in rooms if (r.room_type or '').lower() == 'lab']

        valid_lab_slot_indices = []
        idx = 0
        while idx < len(time_slots) - 1:
            s1, s2 = time_slots[idx], time_slots[idx + 1]
            if s1.end_time == s2.start_time and not self._is_break_time(s1) and not self._is_break_time(s2):
                valid_lab_slot_indices.append(idx)
                idx += 2
            else:
                idx += 1

        valid_theory_slot_indices = [
            i for i, s in enumerate(time_slots) if not self._is_break_time(s)
        ]
        slot_idx_map = {ts.id: i for i, ts in enumerate(time_slots)}
        day_index = {d: i for i, d in enumerate(self.day_order)}

        rng = random.Random(attempt_seed * 7919)
        lab_sessions = [cs for cs in class_sessions if cs.duration_slots == 2]
        theory_sessions = self._interleave_theory_sessions(
            [cs for cs in class_sessions if cs.duration_slots != 2],
            sections_by_id,
            subjects_by_id,
        )

        lab_rounds = self._build_lab_rounds(lab_sessions, sections_by_id, subjects_by_id, lab_rooms)

        placements: List[Dict] = []
        used_rooms: Set[Tuple[str, str, str]] = set(getattr(self, '_external_used_rooms', set()))
        used_room_numbers: Set[Tuple[str, str, str]] = set(getattr(self, '_external_used_room_numbers', set()))
        used_teachers: Set[Tuple[str, str, str]] = set(getattr(self, '_external_used_teachers', set()))
        teacher_week_hours: Dict[str, int] = defaultdict(int, getattr(self, '_external_teacher_week_hours', {}))
        teacher_day_hours: Dict[Tuple[str, str], int] = defaultdict(int, getattr(self, '_external_teacher_day_hours', {}))
        used_full_section: Set[Tuple[str, str, str]] = set()
        used_batch_section: Set[Tuple[str, str, str, str]] = set()
        used_any_batch_section: Set[Tuple[str, str, str]] = set()
        theory_teacher_lock: Dict[Tuple[str, str], str] = {}
        soft_avoid_rooms = getattr(self, '_soft_avoid_rooms', set())
        soft_avoid_room_numbers = getattr(self, '_soft_avoid_room_numbers', set())
        room_usage_count: Dict[str, int] = defaultdict(int)
        section_subject_day_count: Dict[Tuple[str, str, str], int] = defaultdict(int)
        section_day_period_count: Dict[Tuple[str, str], int] = defaultdict(int)
        section_day_lab_blocks: Dict[Tuple[str, str], int] = defaultdict(int)
        section_day_slot_indices: Dict[Tuple[str, str], Set[int]] = defaultdict(set)

        # Precompute total theory hours needed per (section, subject) and reserve capacity
        # so Stage 1 (labs) never starves Stage 2 (theory locking) when shared teachers are tight.
        theory_hours_remaining: Dict[Tuple[str, str], int] = defaultdict(int)
        theory_cands_by_ss: Dict[Tuple[str, str], List[str]] = {}
        for tsess in theory_sessions:
            ss_key = (tsess.section_id, tsess.subject_id)
            theory_hours_remaining[ss_key] += 1
            if ss_key not in theory_cands_by_ss:
                raw_cands = list(self._session_teacher_candidates.get(tsess.id) or ([tsess.teacher_id] if tsess.teacher_id else []))
                theory_cands_by_ss[ss_key] = [
                    tid for tid in raw_cands
                    if (teachers_by_id.get(tid) is None or not getattr(teachers_by_id.get(tid), 'is_on_leave', False))
                ]

        sole_teacher_reserved_theory: Dict[str, int] = defaultdict(int)
        multi_theory_requirements_by_pool: Dict[Tuple[str, ...], List[int]] = defaultdict(list)
        for ss_key, hrs in theory_hours_remaining.items():
            cands = theory_cands_by_ss.get(ss_key, [])
            if len(cands) == 1:
                sole_teacher_reserved_theory[cands[0]] += hrs
            elif len(cands) > 1:
                multi_theory_requirements_by_pool[tuple(sorted(cands))].append(hrs)

        def _within_limits(tid: str, day: str, add_hours: int, reserve_theory: bool = False) -> bool:
            teacher = teachers_by_id.get(tid)
            if not teacher:
                return True
            reserved = sole_teacher_reserved_theory.get(tid, 0) if reserve_theory else 0
            if teacher.max_hours_per_week and (teacher_week_hours[tid] + add_hours + reserved) > teacher.max_hours_per_week:
                return False
            if teacher.max_hours_per_day and (teacher_day_hours[(tid, day)] + add_hours) > teacher.max_hours_per_day:
                return False
            return True

        def _theory_pools_feasible_with(extra_hours: Dict[str, int]) -> bool:
            for pool_tids, block_hours_list in multi_theory_requirements_by_pool.items():
                if not block_hours_list:
                    continue
                avail_per_t = []
                for tid in pool_tids:
                    t_obj = teachers_by_id.get(tid)
                    if not t_obj or not t_obj.max_hours_per_week:
                        avail_per_t.append(999)
                    else:
                        rem = t_obj.max_hours_per_week - teacher_week_hours[tid] - extra_hours.get(tid, 0) - sole_teacher_reserved_theory.get(tid, 0)
                        avail_per_t.append(max(0, rem))
                if sum(avail_per_t) < sum(block_hours_list):
                    return False
                # Verify whole-block locking feasibility using exact largest-block greedy fit
                sorted_blocks = sorted(block_hours_list, reverse=True)
                rem_list = list(avail_per_t)
                for blk in sorted_blocks:
                    # Pick teacher with smallest sufficient remaining capacity (best-fit)
                    best_idx = -1
                    best_rem = 10**9
                    for i_r, r_val in enumerate(rem_list):
                        if r_val >= blk and r_val < best_rem:
                            best_rem = r_val
                            best_idx = i_r
                    if best_idx < 0:
                        return False
                    rem_list[best_idx] -= blk
            return True

        def _teacher_available(teacher: Teacher, day: str, needed_slots: List[TimeSlot]) -> bool:
            if not teacher or getattr(teacher, 'is_on_leave', False):
                return False
            for ts in needed_slots:
                for us in (teacher.unavailable_slots or []):
                    if (us.day_of_week or '').lower() == day.lower():
                        if us.start_time < ts.end_time and us.end_time > ts.start_time:
                            return False
            return True

        def _room_available(room: Room, day: str) -> bool:
            records = getattr(room, 'available_slots', []) or []
            if not records:
                return True
            day_records = [r for r in records if (r.day_of_week or '').lower() == day.lower()]
            return not day_records or any(bool(r.is_available) for r in day_records)

        def _room_is_free(room: Room, day: str, needed_slots: List[TimeSlot]) -> bool:
            rnum = (room.room_number or '').strip().upper()
            for ts in needed_slots:
                if (room.id, day, ts.id) in used_rooms:
                    return False
                if rnum and (rnum, day, ts.id) in used_room_numbers:
                    return False
            return True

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
            return False

        # ------------------------------------------------------------------
        # Stage 1: Backtracking over parallel lab rounds
        # ------------------------------------------------------------------
        if lab_rounds:
            free_counts_per_block = []
            for day in self.day_order:
                for s_idx in valid_lab_slot_indices:
                    needed_slots = [time_slots[s_idx], time_slots[s_idx + 1]]
                    free_cnt = sum(
                        1 for r in lab_rooms
                        if _room_available(r, day) and _room_is_free(r, day, needed_slots)
                    )
                    if free_cnt > 0:
                        free_counts_per_block.append(free_cnt)
            if sum(len(rnd) for rnd in lab_rounds) > sum(free_counts_per_block):
                logger.warning('[CRT] Lab rounds exceed available lab room-blocks in current scope')
                return None
            for k_size in {len(rnd) for rnd in lab_rounds if len(rnd) >= 2}:
                if sum(1 for rnd in lab_rounds if len(rnd) >= k_size) > sum(c // k_size for c in free_counts_per_block):
                    logger.warning('[CRT] Insufficient %d-room parallel blocks for lab rounds in current scope', k_size)
                    return None

        lab_nodes = 0
        max_lab_nodes = 20000

        def backtrack_labs(r_idx: int) -> bool:
            nonlocal lab_nodes
            if r_idx >= len(lab_rounds):
                return True
            lab_nodes += 1
            if lab_nodes > max_lab_nodes:
                return False

            rnd = lab_rounds[r_idx]
            sec_id = rnd[0].section_id
            section = sections_by_id.get(sec_id)
            num_batches = len(section.student_batches) if section and section.student_batches else 3
            needed_cap = math.ceil((section.student_count if section and section.student_count else 60) / max(1, num_batches))

            block_options = []
            for d_idx, day in enumerate(self.day_order):
                labs_today = section_day_lab_blocks[(sec_id, day)]
                for b_pos, s_idx in enumerate(valid_lab_slot_indices):
                    needed_slots = [time_slots[s_idx], time_slots[s_idx + 1]]
                    if any(_section_conflict(cs, day, needed_slots) for cs in rnd):
                        continue
                    # Spread rounds across distinct days (labs_today == 0 first), minimize soft cross-semester
                    # room overlap when Mode 2 is active, and rotate morning/afternoon blocks.
                    ext_free_cnt = sum(
                        1 for r in lab_rooms
                        if _room_available(r, day) and _room_is_free(r, day, needed_slots)
                        and not any(
                            (r.id, day, ts.id) in soft_avoid_rooms
                            or ((r.room_number or '').strip().upper(), day, ts.id) in soft_avoid_room_numbers
                            for ts in needed_slots
                        )
                    )
                    ext_shortfall = max(0, len(rnd) - ext_free_cnt)
                    block_rot = abs(b_pos - ((d_idx + attempt_seed) % max(1, len(valid_lab_slot_indices))))
                    block_options.append((
                        labs_today,
                        ext_shortfall,
                        section_day_period_count[(sec_id, day)],
                        block_rot,
                        rng.random() if attempt_seed > 1 else (d_idx + attempt_seed) % 5,
                        day,
                        s_idx,
                        needed_slots,
                    ))
            block_options.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4]))

            for _, _, _, _, _, day, s_idx, needed_slots in block_options:
                # Match lab sessions in rnd to distinct teachers and distinct lab rooms while
                # preserving Stage 2 theory locking capacity across shared faculty pools.
                room_pools_per_session: List[List[Room]] = []
                cand_lists_per_session: List[List[str]] = []
                pre_feasible = True
                for cs in rnd:
                    rpool = [
                        r for r in lab_rooms
                        if _room_available(r, day)
                        and _room_is_free(r, day, needed_slots)
                        and (r.capacity or 0) >= needed_cap
                    ]
                    rpool.sort(key=lambda r: (
                        1 if any(
                            (r.id, day, ts.id) in soft_avoid_rooms
                            or ((r.room_number or '').strip().upper(), day, ts.id) in soft_avoid_room_numbers
                            for ts in needed_slots
                        ) else 0,
                        room_usage_count[r.id],
                        rng.random() if attempt_seed > 1 else 0.0,
                        r.room_number or '',
                    ))
                    cands = [
                        tid for tid in (self._session_teacher_candidates.get(cs.id) or ([cs.teacher_id] if cs.teacher_id else []))
                        if _teacher_available(teachers_by_id.get(tid), day, needed_slots)
                        and not any((tid, day, ts.id) in used_teachers for ts in needed_slots)
                        and _within_limits(tid, day, 2, reserve_theory=True)
                    ]
                    # Prefer teachers with more unreserved spare capacity so constrained theory teachers stay available
                    cands.sort(key=lambda tid: (
                        teacher_week_hours[tid] + sole_teacher_reserved_theory.get(tid, 0),
                        teacher_day_hours[(tid, day)],
                    ))
                    if not rpool or not cands:
                        pre_feasible = False
                        break
                    room_pools_per_session.append(rpool)
                    cand_lists_per_session.append(cands)

                if not pre_feasible:
                    continue

                chosen_teachers: List[str] = []
                chosen_rooms: List[Room] = []
                trial_tids: Set[str] = set()
                trial_rids: Set[str] = set()
                trial_rnums: Set[str] = set()
                trial_extra_hrs: Dict[str, int] = defaultdict(int)

                def _match_round(pos: int) -> bool:
                    if pos >= len(rnd):
                        return _theory_pools_feasible_with(trial_extra_hrs)
                    picked_room = next(
                        (
                            r for r in room_pools_per_session[pos]
                            if r.id not in trial_rids
                            and (r.room_number or '').strip().upper() not in trial_rnums
                        ),
                        None,
                    )
                    if not picked_room:
                        return False
                    rnum_p = (picked_room.room_number or '').strip().upper()
                    trial_rids.add(picked_room.id)
                    if rnum_p:
                        trial_rnums.add(rnum_p)
                    chosen_rooms.append(picked_room)

                    for tid in cand_lists_per_session[pos]:
                        if tid in trial_tids:
                            continue
                        trial_tids.add(tid)
                        trial_extra_hrs[tid] += 2
                        chosen_teachers.append(tid)
                        if _match_round(pos + 1):
                            return True
                        chosen_teachers.pop()
                        trial_extra_hrs[tid] -= 2
                        trial_tids.discard(tid)

                    chosen_rooms.pop()
                    trial_rids.discard(picked_room.id)
                    if rnum_p:
                        trial_rnums.discard(rnum_p)
                    return False

                if not _match_round(0):
                    continue

                # Commit round
                added_placements = []
                for cs, tid, room in zip(rnd, chosen_teachers, chosen_rooms):
                    batch = (cs.batch or '').strip().upper()
                    rnum = (room.room_number or '').strip().upper()
                    teacher_week_hours[tid] += 2
                    teacher_day_hours[(tid, day)] += 2
                    room_usage_count[room.id] += 1
                    for ts in needed_slots:
                        used_teachers.add((tid, day, ts.id))
                        used_rooms.add((room.id, day, ts.id))
                        if rnum:
                            used_room_numbers.add((rnum, day, ts.id))
                        used_batch_section.add((cs.section_id, batch, day, ts.id))
                        used_any_batch_section.add((cs.section_id, day, ts.id))
                    p = {
                        'class_session_id': cs.id,
                        'section_id': cs.section_id,
                        'day': day,
                        'time_slot_id': needed_slots[0].id,
                        'room_id': room.id,
                        'teacher_id': tid,
                        'secondary_teacher_id': None,
                        'batch': batch,
                        'subject_hours': 2,
                        'is_lab': True,
                    }
                    placements.append(p)
                    added_placements.append(p)

                # Parallel batch labs consume two section-wide hours, regardless of
                # how many batches occupy separate rooms during the round.
                section_day_period_count[(sec_id, day)] += 2
                section_day_lab_blocks[(sec_id, day)] += 1
                section_day_slot_indices[(sec_id, day)].update({s_idx, s_idx + 1})

                if backtrack_labs(r_idx + 1):
                    return True

                # Undo round
                section_day_lab_blocks[(sec_id, day)] -= 1
                section_day_period_count[(sec_id, day)] -= 2
                section_day_slot_indices[(sec_id, day)].difference_update({s_idx, s_idx + 1})
                for _ in added_placements:
                    placements.pop()
                for cs, tid, room in zip(rnd, chosen_teachers, chosen_rooms):
                    batch = (cs.batch or '').strip().upper()
                    rnum = (room.room_number or '').strip().upper()
                    teacher_week_hours[tid] -= 2
                    teacher_day_hours[(tid, day)] -= 2
                    room_usage_count[room.id] -= 1
                    for ts in needed_slots:
                        used_teachers.discard((tid, day, ts.id))
                        used_rooms.discard((room.id, day, ts.id))
                        if rnum:
                            used_room_numbers.discard((rnum, day, ts.id))
                        used_batch_section.discard((cs.section_id, batch, day, ts.id))
                        if not any(
                            p['section_id'] == cs.section_id and p['batch'] and p['day'] == day
                            and (p['time_slot_id'] == needed_slots[0].id)
                            for p in placements
                        ):
                            used_any_batch_section.discard((cs.section_id, day, ts.id))

            return False

        if not backtrack_labs(0):
            logger.warning('[CRT] Lab round backtracking failed on attempt %d', attempt_seed)
            return None

        # ------------------------------------------------------------------
        # Stage 2: MRV Backtracking over theory sessions
        # ------------------------------------------------------------------
        # Order theory sessions by MRV: fewest teacher candidates first, then group by (section, subject)
        # while interleaving sections so shared teachers balance across sections.
        subj_freq = defaultdict(int)
        for cs in theory_sessions:
            subj_freq[(cs.section_id, cs.subject_id)] += 1

        theory_sessions.sort(
            key=lambda cs: (
                len(self._session_teacher_candidates.get(cs.id) or ([cs.teacher_id] if cs.teacher_id else [])),
                -subj_freq[(cs.section_id, cs.subject_id)],
                subjects_by_id.get(cs.subject_id).code if subjects_by_id.get(cs.subject_id) else '',
                # Keep sections interleaved within each subject. Sorting by
                # section first schedules every class for Section A before
                # Section B and creates avoidable shared-faculty dead ends.
                sections_by_id.get(cs.section_id).name if sections_by_id.get(cs.section_id) else '',
                cs.id,
                rng.random() if attempt_seed > 1 else 0.0,
            )
        )
        remaining_theory_by_section = [defaultdict(int) for _ in range(len(theory_sessions) + 1)]
        for idx_t in range(len(theory_sessions) - 1, -1, -1):
            remaining_theory_by_section[idx_t].update(remaining_theory_by_section[idx_t + 1])
            remaining_theory_by_section[idx_t][theory_sessions[idx_t].section_id] += 1

        theory_nodes = 0
        max_theory_nodes = 120000

        def backtrack_theory(idx_t: int) -> bool:
            nonlocal theory_nodes
            remaining_by_section = remaining_theory_by_section[idx_t]
            for section_id in sections_by_id:
                uncovered_days = sum(
                    1 for day in self.day_order
                    if section_day_period_count[(section_id, day)] == 0
                )
                if uncovered_days > remaining_by_section.get(section_id, 0):
                    return False
            if idx_t >= len(theory_sessions):
                return True
            theory_nodes += 1
            if theory_nodes > max_theory_nodes:
                return False

            session = theory_sessions[idx_t]
            sec_id = session.section_id
            subj_id = session.subject_id
            section = sections_by_id.get(sec_id)
            sec_students = section.student_count if section and section.student_count else 60
            home_id = self._section_home_rooms.get(sec_id)

            # Determine eligible teacher(s) for this (section, subject)
            locked_tid = theory_teacher_lock.get((sec_id, subj_id))
            if locked_tid:
                teacher_choices = [locked_tid]
            else:
                rem_needed = theory_hours_remaining[(sec_id, subj_id)]
                raw_cands = list(self._session_teacher_candidates.get(session.id) or ([session.teacher_id] if session.teacher_id else []))
                teacher_choices = []
                for tid in raw_cands:
                    t_obj = teachers_by_id.get(tid)
                    if not t_obj or getattr(t_obj, 'is_on_leave', False):
                        continue
                    if t_obj.max_hours_per_week and (teacher_week_hours[tid] + rem_needed) > t_obj.max_hours_per_week:
                        continue
                    teacher_choices.append(tid)
                teacher_choices.sort(key=lambda tid: (teacher_week_hours[tid], rng.random() if attempt_seed > 1 else 0.0))

            if not teacher_choices:
                return False

            # Build candidate (day, slot_idx) sorted by:
            # 1) distinct days for subject (same_day_subj == 0)
            # 2) lower daily total load for section (5-day balance!)
            # 3) avoid consecutive days for subject
            # 4) avoid 16:00-17:00 unless needed
            # 5) compact schedule (adjacent to existing periods on that day, fewer gaps)
            day_slot_options = []
            for d_idx, day in enumerate(self.day_order):
                same_day = section_subject_day_count[(sec_id, subj_id, day)]
                daily_limit = project_daily_theory_limit(subjects_by_id.get(subj_id))
                if same_day >= daily_limit:
                    continue
                day_load = section_day_period_count[(sec_id, day)]
                adj_subj_penalty = 0
                if d_idx > 0 and section_subject_day_count[(sec_id, subj_id, self.day_order[d_idx - 1])] > 0:
                    adj_subj_penalty += 1
                if d_idx < len(self.day_order) - 1 and section_subject_day_count[(sec_id, subj_id, self.day_order[d_idx + 1])] > 0:
                    adj_subj_penalty += 1

                existing_s_indices = section_day_slot_indices[(sec_id, day)]
                for s_idx in valid_theory_slot_indices:
                    ts = time_slots[s_idx]
                    if _section_conflict(session, day, [ts]):
                        continue
                    is_late = 1 if (ts.start_time and ts.start_time.hour >= 16) else 0
                    if existing_s_indices:
                        lo, hi = min(existing_s_indices), max(existing_s_indices)
                        # Prefer filling inside [lo, hi], then growing backward toward 09:00, then forward
                        if lo <= s_idx <= hi:
                            gap_score = 0
                        elif s_idx == lo - 1:
                            gap_score = 1
                        elif s_idx == hi + 1:
                            gap_score = 2
                        else:
                            gap_score = 3 + min(abs(s_idx - lo), abs(s_idx - hi))
                    else:
                        gap_score = s_idx

                    day_slot_options.append((
                        day_load,
                        adj_subj_penalty,
                        is_late,
                        gap_score,
                        rng.random() if attempt_seed > 1 else (d_idx + attempt_seed) % 5,
                        s_idx,
                        day,
                        ts,
                    ))

            day_slot_options.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4], item[5]))

            for _, _, _, _, _, s_idx, day, ts in day_slot_options:
                # Select free room (prefer dedicated home room)
                room_pool = [
                    r for r in lecture_rooms
                    if _room_available(r, day) and _room_is_free(r, day, [ts])
                    and (r.capacity or 0) >= sec_students
                ]
                if not room_pool:
                    continue
                chosen_room = next((r for r in room_pool if r.id == home_id), None)
                if not chosen_room or (chosen_room.id, day, ts.id) in soft_avoid_rooms or (
                    (chosen_room.room_number or '').strip().upper(), day, ts.id
                ) in soft_avoid_room_numbers:
                    chosen_room = min(
                        room_pool,
                        key=lambda r: (
                            1 if (r.id, day, ts.id) in soft_avoid_rooms or (
                                (r.room_number or '').strip().upper(), day, ts.id
                            ) in soft_avoid_room_numbers else 0,
                            0 if r.id == home_id else 1,
                            0 if (r.room_type or '').lower() == 'lecture' else 1,
                            room_usage_count[r.id],
                            r.room_number or '',
                        ),
                    )
                rnum = (chosen_room.room_number or '').strip().upper()

                for tid in teacher_choices:
                    teacher = teachers_by_id.get(tid)
                    if not _teacher_available(teacher, day, [ts]):
                        continue
                    if (tid, day, ts.id) in used_teachers:
                        continue
                    if not _within_limits(tid, day, 1):
                        continue

                    # Commit theory placement
                    teacher_week_hours[tid] += 1
                    teacher_day_hours[(tid, day)] += 1
                    used_teachers.add((tid, day, ts.id))
                    used_rooms.add((chosen_room.id, day, ts.id))
                    if rnum:
                        used_room_numbers.add((rnum, day, ts.id))
                    used_full_section.add((sec_id, day, ts.id))
                    room_usage_count[chosen_room.id] += 1
                    section_subject_day_count[(sec_id, subj_id, day)] += 1
                    section_day_period_count[(sec_id, day)] += 1
                    section_day_slot_indices[(sec_id, day)].add(s_idx)
                    set_lock = False
                    if (sec_id, subj_id) not in theory_teacher_lock:
                        theory_teacher_lock[(sec_id, subj_id)] = tid
                        set_lock = True

                    placements.append({
                        'class_session_id': session.id,
                        'section_id': sec_id,
                        'day': day,
                        'time_slot_id': ts.id,
                        'room_id': chosen_room.id,
                        'teacher_id': tid,
                        'secondary_teacher_id': None,
                        'batch': '',
                        'subject_hours': 1,
                        'is_lab': False,
                    })

                    if backtrack_theory(idx_t + 1):
                        return True

                    # Undo theory placement
                    placements.pop()
                    if set_lock:
                        theory_teacher_lock.pop((sec_id, subj_id), None)
                    section_day_slot_indices[(sec_id, day)].discard(s_idx)
                    section_day_period_count[(sec_id, day)] -= 1
                    section_subject_day_count[(sec_id, subj_id, day)] -= 1
                    room_usage_count[chosen_room.id] -= 1
                    used_full_section.discard((sec_id, day, ts.id))
                    if rnum:
                        used_room_numbers.discard((rnum, day, ts.id))
                    used_rooms.discard((chosen_room.id, day, ts.id))
                    used_teachers.discard((tid, day, ts.id))
                    teacher_day_hours[(tid, day)] -= 1
                    teacher_week_hours[tid] -= 1

            return False

        if not backtrack_theory(0):
            logger.warning('[CRT] Theory backtracking failed on attempt %d (nodes=%d)', attempt_seed, theory_nodes)
            return None

        # Post-pass: attach free qualified secondary lab teachers where available within workload limits
        for p in placements:
            if not p.get('is_lab'):
                continue
            s_idx = slot_idx_map.get(p['time_slot_id'])
            if s_idx is None or s_idx + 1 >= len(time_slots):
                continue
            needed_slots = [time_slots[s_idx], time_slots[s_idx + 1]]
            candidates = list(self._session_teacher_candidates.get(p['class_session_id']) or [])
            candidates.sort(key=lambda tid: teacher_week_hours[tid])
            for tid in candidates:
                if tid == p['teacher_id']:
                    continue
                teacher = teachers_by_id.get(tid)
                if not _teacher_available(teacher, p['day'], needed_slots):
                    continue
                if any((tid, p['day'], ts.id) in used_teachers for ts in needed_slots):
                    continue
                if not _within_limits(tid, p['day'], len(needed_slots)):
                    continue
                p['secondary_teacher_id'] = tid
                teacher_week_hours[tid] += len(needed_slots)
                teacher_day_hours[(tid, p['day'])] += len(needed_slots)
                for ts in needed_slots:
                    used_teachers.add((tid, p['day'], ts.id))
                break

        return placements

    @staticmethod
    def _interleave_theory_sessions(
        sessions: List[ClassSession],
        sections_by_id: Dict[str, Section],
        subjects_by_id: Dict[str, Subject],
    ) -> List[ClassSession]:
        """Interleave section and subject periods so shared-teacher conflicts surface early."""
        grouped: Dict[Tuple[str, str], List[ClassSession]] = defaultdict(list)
        for session in sessions:
            grouped[(session.section_id, session.subject_id)].append(session)

        section_ids = sorted(
            {section_id for section_id, _ in grouped},
            key=lambda section_id: (sections_by_id.get(section_id).name or '') if sections_by_id.get(section_id) else section_id,
        )
        subject_ids = sorted(
            {subject_id for _, subject_id in grouped},
            key=lambda subject_id: (subjects_by_id.get(subject_id).code or '') if subjects_by_id.get(subject_id) else subject_id,
        )
        for group in grouped.values():
            group.sort(key=lambda item: item.id)

        ordered = []
        max_periods = max((len(group) for group in grouped.values()), default=0)
        for period_index in range(max_periods):
            for subject_id in subject_ids:
                for section_id in section_ids:
                    group = grouped.get((section_id, subject_id), [])
                    if period_index < len(group):
                        ordered.append(group[period_index])
        return ordered

    def _is_break_time(self, time_slot: TimeSlot) -> bool:
        """Check if time slot overlaps with break/lunch."""
        if not time_slot or not time_slot.start_time or not time_slot.end_time:
            return False
        for break_info in BREAK_TIMES.values():
            if time_slot.start_time < break_info['end'] and time_slot.end_time > break_info['start']:
                return True
        return False

    def _compute_fitness(
        self,
        plan: List[Dict],
        class_sessions: List[ClassSession],
        caches: Optional[Dict] = None,
    ) -> float:
        """Compute timetable fitness via ontology-aware FitnessEvaluator (invalid solutions never score 100%)."""
        if not plan or not class_sessions:
            return 0.0
        caches = caches or {}
        atomic_slots = caches.get('atomic_slots') or _filter_atomic_slots(
            TimeSlot.query.filter_by(institution_id=self.institution_id, is_active=True).order_by(TimeSlot.slot_order).all()
        )
        rooms = list((caches.get('rooms_by_id') or {}).values()) or Room.query.filter_by(institution_id=self.institution_id).all()
        teachers = list((caches.get('teachers_by_id') or {}).values()) or Teacher.query.join(Teacher.department).filter(Department.institution_id == self.institution_id).all()
        subjects = list((caches.get('subjects_by_id') or {}).values()) or Subject.query.filter(Subject.id.in_({cs.subject_id for cs in class_sessions})).all()
        sections = list((caches.get('sections_by_id') or {}).values()) or Section.query.filter(Section.id.in_({cs.section_id for cs in class_sessions})).all()

        chrom = Chromosome.from_plan(
            plan=plan,
            class_sessions=class_sessions,
            time_slots=atomic_slots,
            rooms=rooms,
            teachers=teachers,
            subjects=subjects,
            sections=sections,
            teacher_candidates_map=self._session_teacher_candidates,
            section_home_rooms=self._section_home_rooms,
        )
        return self.fitness_evaluator.evaluate(chrom)

    def _build_section_reports(
        self,
        timetable: Timetable,
        caches: Dict,
        violation_objs: List[ConstraintViolation],
    ) -> List[Dict]:
        """Build a detailed validation summary report for every section in the semester."""
        subjects_by_id = caches.get('subjects_by_id') or {}
        sections_by_id = caches.get('sections_by_id') or {}
        sessions = list(timetable.class_sessions or [])

        by_section: Dict[str, List[ClassSession]] = defaultdict(list)
        for sess in sessions:
            by_section[sess.section_id].append(sess)

        reports = []
        for sec_id in sorted(sections_by_id.keys(), key=lambda sid: sections_by_id[sid].name or ''):
            sec = sections_by_id[sec_id]
            sec_sessions = by_section.get(sec_id, [])
            day_hours = {d: 0 for d in WEEKDAYS}
            subject_hours = defaultdict(lambda: {'theory': 0, 'lab': 0, 'batches': set()})
            lab_rooms_used = set()

            for s in sec_sessions:
                if not s.is_scheduled or not s.day_of_week:
                    continue
                dur = max(1, int(s.duration_slots or 1))
                is_lab = dur >= 2 or bool((s.batch or '').strip())
                if s.day_of_week in day_hours and not is_lab:
                    day_hours[s.day_of_week] += dur
                elif s.day_of_week in day_hours and is_lab:
                    # Count distinct lab blocks per day separately or track batch hours
                    pass
                subj = subjects_by_id.get(s.subject_id)
                code = subj.code if subj else s.subject_id
                if is_lab:
                    subject_hours[code]['lab'] += dur
                    if s.batch:
                        subject_hours[code]['batches'].add(s.batch)
                    if s.room:
                        lab_rooms_used.add(s.room.room_number)
                else:
                    subject_hours[code]['theory'] += dur

            for subject in sec.subjects or []:
                subject_hours.setdefault(
                    subject.code or subject.id,
                    {'theory': 0, 'lab': 0, 'batches': set()},
                )

            # Compute effective section load per day (theory hours + 2h per distinct lab block)
            day_lab_blocks = defaultdict(set)
            for s in sec_sessions:
                if s.is_scheduled and (s.duration_slots or 1) >= 2 and s.day_of_week in day_hours:
                    day_lab_blocks[s.day_of_week].add(s.time_slot_id)
            effective_day_hours = {
                d: day_hours[d] + 2 * len(day_lab_blocks[d])
                for d in WEEKDAYS
            }

            sec_violations = [
                v.message for v in violation_objs
                if v.severity == 'critical'
                and isinstance(v.details, dict)
                and v.details.get('section_id') == sec_id
            ]
            missing_days = [d for d in WEEKDAYS if effective_day_hours[d] == 0]
            subject_reports = {}
            for subject in sec.subjects or []:
                code = subject.code or subject.id
                generated = subject_hours[code]
                required_theory = required_theory_hours(subject)
                required_lab = required_lab_hours(subject)
                lab_by_batch = defaultdict(int)
                for session in sec_sessions:
                    if session.subject_id == subject.id and session.is_scheduled and session.batch:
                        lab_by_batch[session.batch.strip().upper()] += max(1, int(session.duration_slots or 1))
                batch_codes = sorted(
                    (batch.batch_code or '').strip().upper()
                    for batch in (sec.student_batches or [])
                    if (batch.batch_code or '').strip()
                )
                subject_reports[code] = {
                    'theory_hours': generated['theory'],
                    'required_theory_hours': required_theory,
                    'missing_theory_hours': max(0, required_theory - generated['theory']),
                    'lab_hours_total': generated['lab'],
                    'required_lab_hours_per_batch': required_lab,
                    'lab_hours_per_batch': {batch: lab_by_batch.get(batch, 0) for batch in batch_codes},
                    'missing_lab_hours_per_batch': {
                        batch: max(0, required_lab - lab_by_batch.get(batch, 0))
                        for batch in batch_codes
                    },
                    'batches': sorted(generated['batches']),
                }
            subject_hours_valid = all(
                item['theory_hours'] == item['required_theory_hours']
                and not any(item['missing_lab_hours_per_batch'].values())
                for item in subject_reports.values()
            )
            reports.append({
                'section_id': sec_id,
                'section': sec.name,
                'valid': len(sec_violations) == 0 and not missing_days and subject_hours_valid,
                'days_covered': [d for d in WEEKDAYS if effective_day_hours[d] > 0],
                'missing_days': missing_days,
                'daily_hours': effective_day_hours,
                'lab_rooms_used': sorted(lab_rooms_used),
                'subjects': subject_reports,
                'critical_violations': sec_violations,
            })
        return reports

    def _format_timetable(self, timetable: Timetable, caches: Optional[Dict] = None) -> Dict:
        """Format timetable object for JSON response with per-section & overall validation reports."""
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
            'id': timetable.id,
            'timetable_id': timetable.id,
            'semester_id': timetable.semester_id,
            'institution_id': timetable.institution_id,
            'name': timetable.name,
            'solution_number': timetable.solution_number,
            'fitness_score': timetable.fitness_score,
            'constraint_violations': timetable.constraint_violations,
            'hard_constraint_valid': timetable.constraint_violations == 0,
            'validation_report': [
                {
                    'type': v.violation_type,
                    'severity': v.severity,
                    'message': v.message,
                    'details': v.details,
                }
                for v in violation_objs
            ],
            'section_reports': self._build_section_reports(timetable, caches, violation_objs),
            'sessions': sessions,
        }
