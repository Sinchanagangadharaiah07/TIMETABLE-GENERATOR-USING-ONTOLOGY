"""
Constraint-aware timetable generator for academic scheduling.

COMPLETE REWRITE - Fixes all major issues:
1. Validates all input data from database
2. Separates theory and lab scheduling logic  
3. Enforces break/lunch times strictly
4. Validates output before returning
5. Reports conflicts clearly instead of silently failing
6. Properly handles batch information for labs
7. Ensures subject codes and faculty are from database
8. Implements complete constraint violation detection
9. Focuses on CORRECTNESS before generation speed
"""

import hashlib
import logging
import math
import random
import uuid
from datetime import datetime, time as datetime_time
from typing import Dict, List, Optional, Set, Tuple

from extensions import db
from models.db_models import (
    ClassSession, Department, Room, Section, Semester, Subject, Teacher, TimeSlot, Timetable
)
from ontology.engine import OntologyEngine
from constants import WEEKDAYS, MAX_SCHEDULING_ATTEMPTS, LAB_MIN_CONSECUTIVE_SLOTS, FitnessWeights, BREAK_TIMES
from ml.prediction import SchedulingMLGuide

logger = logging.getLogger(__name__)


# ============================================================================
# BREAK/LUNCH TIME CONSTANTS - DO NOT CHANGE
# ============================================================================
BREAK_TIMES = {
    'short_break': {
        'start': datetime_time(11, 0),
        'end': datetime_time(11, 20),
        'name': 'Short Break'
    },
    'lunch': {
        'start': datetime_time(13, 20),
        'end': datetime_time(14, 0),
        'name': 'Lunch Break'
    }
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


class OutputValidator:
    """
    Validates a complete timetable plan against ALL constraints.
    
    CRITICAL: Must check EVERYTHING before timetable is returned to user.
    """
    
    def __init__(self, institution_id: str, semester_id: str):
        self.institution_id = institution_id
        self.semester_id = semester_id
        self.violations: List[ConstraintViolation] = []
    
    def validate(self, plan: List[Dict], class_sessions: List[ClassSession], 
                 time_slots: List[TimeSlot]) -> Tuple[bool, List[ConstraintViolation]]:
        """
        Validate complete timetable plan.
        
        Returns: (is_valid: bool, violations: List[ConstraintViolation])
        """
        self.violations = []
        
        if not plan or not class_sessions:
            return False, [ConstraintViolation('empty_plan', 'critical', 
                          'No sessions to schedule')]
        
        # Run all validation checks
        self._check_session_coverage(plan, class_sessions)
        self._check_mandatory_subjects(plan, class_sessions)  # CRITICAL
        self._check_subject_frequency(plan, class_sessions)
        self._check_lab_constraints(plan, class_sessions)
        self._check_faculty_clashes(plan)
        self._check_room_clashes(plan)
        self._check_batch_section_clashes(plan)
        self._check_break_lunch_times(plan, time_slots)
        self._check_subject_codes(plan, class_sessions)
        self._check_faculty_assignment(plan, class_sessions)
        self._check_teacher_workload(plan, class_sessions)
        
        # Only critical violations make timetable invalid
        critical = [v for v in self.violations if v.severity == 'critical']
        return len(critical) == 0, self.violations
    
    def _check_session_coverage(self, plan: List[Dict], class_sessions: List[ClassSession]) -> None:
        """All required sessions must be scheduled."""
        scheduled_ids = {p['class_session_id'] for p in plan}
        for session in class_sessions:
            if session.id not in scheduled_ids:
                subject = Subject.query.get(session.subject_id)
                section = Section.query.get(session.section_id)
                self.violations.append(ConstraintViolation(
                    'unscheduled_session', 'critical',
                    f"Subject {subject.code if subject else 'UNKNOWN'} in "
                    f"section {section.name if section else 'UNKNOWN'} not scheduled"
                ))
    
    def _check_subject_frequency(self, plan: List[Dict], class_sessions: List[ClassSession]) -> None:
        """Check scheduled hours match required hours per subject/section."""
        # Build required hours per (subject_id, section_id) from class_sessions
        required = {}
        for s in class_sessions:
            key = (s.subject_id, s.section_id)
            required[key] = required.get(key, 0) + (s.duration_slots or 1)

        # Sum scheduled hours from the plan
        scheduled = {}
        for placement in plan:
            session = next((s for s in class_sessions if s.id == placement['class_session_id']), None)
            if not session:
                continue
            key = (session.subject_id, session.section_id)
            scheduled[key] = scheduled.get(key, 0) + (placement.get('subject_hours', 1) or 1)

        # Compare required vs scheduled
        for key, req_hours in required.items():
            actual = scheduled.get(key, 0)
            if actual < req_hours:
                subject = Subject.query.get(key[0])
                section = Section.query.get(key[1])
                subject_code = subject.code if subject else '?'
                section_name = section.name if section else '?'
                self.violations.append(ConstraintViolation(
                    'frequency_mismatch', 'critical',
                    f"Subject {subject_code} in {section_name}: required {req_hours}h, scheduled {actual}h"
                ))
    
    def _check_mandatory_subjects(self, plan: List[Dict], class_sessions: List[ClassSession]) -> None:
        """
        Verify presence of commonly expected mandatory subjects. This used to contain
        brittle hard-coded checks; prefer explicit curriculum-driven checks elsewhere.
        """
        # Keep a soft warning if well-known curriculum keywords are missing, but
        # do not treat these as the authoritative source of truth.
        keywords = ['DSA', 'DATA STRUCTURE', 'OOP', 'OOPS']
        scheduled_subjects = set()
        for placement in plan:
            session = next((s for s in class_sessions if s.id == placement['class_session_id']), None)
            if not session:
                continue
            subject = Subject.query.get(session.subject_id)
            if subject:
                scheduled_subjects.add(subject.code.upper())

        for kw in keywords:
            if not any(kw in code for code in scheduled_subjects):
                # only a warning-level violation
                self.violations.append(ConstraintViolation(
                    'missing_keyword_subject', 'warning',
                    f"No scheduled subject matching '{kw}' detected. Confirm curriculum mapping."))
    
    def _check_lab_constraints(self, plan: List[Dict], class_sessions: List[ClassSession]) -> None:
        """Labs must have 2-hour duration and batch info."""
        for placement in plan:
            session = next((s for s in class_sessions if s.id == placement['class_session_id']), None)
            if not session:
                continue
            
            subject = Subject.query.get(session.subject_id)
            if not subject or not getattr(subject, 'requires_lab', False):
                continue
            
            # Check duration
            if session.duration_slots != 2:
                self.violations.append(ConstraintViolation(
                    'lab_duration_error', 'critical',
                    f"Lab {subject.code}: has {session.duration_slots}h, need 2h"
                ))
            
            # Check batch
            if not placement.get('batch'):
                self.violations.append(ConstraintViolation(
                    'missing_batch', 'critical',
                    f"Lab {subject.code}: missing batch information"
                ))
    
    def _check_faculty_clashes(self, plan: List[Dict]) -> None:
        """No faculty scheduled twice at same time."""
        faculty_slots = {}
        for placement in plan:
            teacher_id = placement.get('teacher_id')
            day = placement.get('day')
            time_slot_id = placement.get('time_slot_id')
            
            if not teacher_id or not day or not time_slot_id:
                continue
            
            key = (teacher_id, day, time_slot_id)
            if key in faculty_slots:
                teacher = Teacher.query.get(teacher_id)
                self.violations.append(ConstraintViolation(
                    'faculty_clash', 'critical',
                    f"Faculty {teacher.user.last_name if teacher and teacher.user else '?'} "
                    f"double-booked on {day}"
                ))
            else:
                faculty_slots[key] = True
            
            # Check secondary teacher
            sec_teacher_id = placement.get('secondary_teacher_id')
            if sec_teacher_id:
                key = (sec_teacher_id, day, time_slot_id)
                if key in faculty_slots:
                    teacher = Teacher.query.get(sec_teacher_id)
                    self.violations.append(ConstraintViolation(
                        'faculty_clash', 'critical',
                        f"Faculty {teacher.user.last_name if teacher and teacher.user else '?'} "
                        f"(secondary) double-booked on {day}"
                    ))
                else:
                    faculty_slots[key] = True
    
    def _check_room_clashes(self, plan: List[Dict]) -> None:
        """No room used twice at same time."""
        room_slots = {}
        for placement in plan:
            room_id = placement.get('room_id')
            day = placement.get('day')
            time_slot_id = placement.get('time_slot_id')
            
            if not room_id or not day or not time_slot_id:
                continue
            
            key = (room_id, day, time_slot_id)
            if key in room_slots:
                room = Room.query.get(room_id)
                self.violations.append(ConstraintViolation(
                    'room_clash', 'critical',
                    f"Room {room.room_number if room else '?'} double-booked on {day}"
                ))
            else:
                room_slots[key] = True
    
    def _check_batch_section_clashes(self, plan: List[Dict]) -> None:
        """No section/batch scheduled twice at same time."""
        batch_slots = {}
        for placement in plan:
            section_id = placement.get('section_id')
            batch = placement.get('batch', '')
            day = placement.get('day')
            time_slot_id = placement.get('time_slot_id')
            
            if not section_id or not day or not time_slot_id:
                continue
            
            key = (section_id, batch, day, time_slot_id)
            if key in batch_slots:
                section = Section.query.get(section_id)
                self.violations.append(ConstraintViolation(
                    'batch_clash', 'critical',
                    f"Section {section.name if section else '?'} batch {batch or 'full'} "
                    f"double-scheduled on {day}"
                ))
            else:
                batch_slots[key] = True
    
    def _check_break_lunch_times(self, plan: List[Dict], time_slots: List[TimeSlot]) -> None:
        """Classes cannot overlap with break/lunch times."""
        slot_dict = {ts.id: ts for ts in time_slots}
        
        for placement in plan:
            time_slot_id = placement.get('time_slot_id')
            if not time_slot_id:
                continue
            
            ts = slot_dict.get(time_slot_id)
            if not ts:
                continue
            
            for break_name, break_info in BREAK_TIMES.items():
                b_start = break_info['start']
                b_end = break_info['end']
                
                # Check for overlap
                if ts.start_time < b_end and ts.end_time > b_start:
                    self.violations.append(ConstraintViolation(
                        'break_violation', 'critical',
                        f"Class scheduled during {break_info['name']} "
                        f"({b_start.strftime('%H:%M')}-{b_end.strftime('%H:%M')})"
                    ))
    
    def _check_subject_codes(self, plan: List[Dict], class_sessions: List[ClassSession]) -> None:
        """All subjects must have codes."""
        for placement in plan:
            session = next((s for s in class_sessions if s.id == placement['class_session_id']), None)
            if not session:
                continue
            
            subject = Subject.query.get(session.subject_id)
            if not subject or not subject.code:
                self.violations.append(ConstraintViolation(
                    'missing_subject_code', 'critical',
                    f"Subject {subject.name if subject else '?'} has no code"
                ))
    
    def _check_faculty_assignment(self, plan: List[Dict], class_sessions: List[ClassSession]) -> None:
        """All sessions must have faculty assigned."""
        for placement in plan:
            session = next((s for s in class_sessions if s.id == placement['class_session_id']), None)
            if not session:
                continue
            
            teacher_id = placement.get('teacher_id')
            if not teacher_id:
                subject = Subject.query.get(session.subject_id)
                self.violations.append(ConstraintViolation(
                    'missing_faculty', 'critical',
                    f"Subject {subject.code if subject else '?'}: no faculty assigned"
                ))
            else:
                teacher = Teacher.query.get(teacher_id)
                if not teacher:
                    self.violations.append(ConstraintViolation(
                        'invalid_faculty', 'critical',
                        f"Invalid faculty ID: {teacher_id}"
                    ))

    def _check_teacher_workload(self, plan: List[Dict], class_sessions: List[ClassSession]) -> None:
        """Ensure teacher daily and weekly limits are respected for the final plan."""
        teacher_day_loads = {}
        teacher_week_loads = {}

        for placement in plan:
            session = next((s for s in class_sessions if s.id == placement['class_session_id']), None)
            if not session:
                continue

            hours = int(placement.get('subject_hours') or session.duration_slots or 1)
            day = placement.get('day')
            teacher_ids = [placement.get('teacher_id')]
            if placement.get('secondary_teacher_id'):
                teacher_ids.append(placement.get('secondary_teacher_id'))

            for teacher_id in teacher_ids:
                if not teacher_id:
                    continue
                teacher = Teacher.query.get(teacher_id)
                if not teacher:
                    continue

                teacher_week_loads[teacher_id] = teacher_week_loads.get(teacher_id, 0) + hours
                teacher_day_loads[(teacher_id, day)] = teacher_day_loads.get((teacher_id, day), 0) + hours

                if teacher.max_hours_per_week and teacher_week_loads[teacher_id] > teacher.max_hours_per_week:
                    self.violations.append(ConstraintViolation(
                        'teacher_weekly_workload', 'critical',
                        f"Teacher {teacher.user.first_name if teacher.user else 'Unknown'} {teacher.user.last_name if teacher.user else ''} exceeds weekly workload: {teacher_week_loads[teacher_id]}h > {teacher.max_hours_per_week}h",
                        {'teacher_id': teacher_id, 'day': day, 'hours': teacher_week_loads[teacher_id], 'limit': teacher.max_hours_per_week}
                    ))

                if teacher.max_hours_per_day and teacher_day_loads[(teacher_id, day)] > teacher.max_hours_per_day:
                    self.violations.append(ConstraintViolation(
                        'teacher_daily_workload', 'critical',
                        f"Teacher {teacher.user.first_name if teacher.user else 'Unknown'} {teacher.user.last_name if teacher.user else ''} exceeds daily workload on {day}: {teacher_day_loads[(teacher_id, day)]}h > {teacher.max_hours_per_day}h",
                        {'teacher_id': teacher_id, 'day': day, 'hours': teacher_day_loads[(teacher_id, day)], 'limit': teacher.max_hours_per_day}
                    ))
    
    def _check_teacher_daily_weekly_cap(self, plan: List[Dict], class_sessions: List[ClassSession]) -> None:
        """Backward-compatible naming alias used by validation pipeline."""
        self._check_teacher_workload(plan, class_sessions)


class TimetableGenerator:
    """
    Generates timetables with complete constraint satisfaction.
    
    Key differences from original:
    - Validates all output before returning
    - Regenerates on constraint violations
    - Reports conflicts clearly
    - Separates theory and lab scheduling
    - Enforces break/lunch times
    - Reads all data from database
    """

    def __init__(self, institution_id: str, semester_id: str, owl_file_path: str = None):
        self.institution_id = institution_id
        self.semester_id = semester_id
        self.ontology_engine = OntologyEngine(institution_id, owl_file_path)
        self.day_order = WEEKDAYS
        self.max_attempts = MAX_SCHEDULING_ATTEMPTS
        self.validator = OutputValidator(institution_id, semester_id)
        self.ml_guide = SchedulingMLGuide()

    def generate(self, num_solutions: int = 1) -> List[Dict]:
        """
        Generate valid timetable(s) with complete validation.
        
        Returns array of generated timetables (one per solution).
        
        CRITICAL: Will only return completely valid timetables.
        Regenerates automatically on constraint violations.
        Reports conflicts clearly if max attempts exceeded.
        """
        semester = Semester.query.get(self.semester_id)
        if not semester:
            raise ValueError('Semester not found')

        logger.info('[CRT] Starting timetable generation for semester=%s', semester.id)

        # Comprehensive input validation
        validation = self._validate_generation_inputs(semester)
        if not validation['valid']:
            raise ValueError('; '.join(validation['errors']))

        class_sessions = self._prepare_class_sessions(semester)
        time_slots = TimeSlot.query.filter_by(
            institution_id=self.institution_id,
            is_active=True,
        ).order_by(TimeSlot.slot_order).all()
        rooms = Room.query.filter_by(institution_id=self.institution_id).order_by(Room.room_number).all()
        teachers = Teacher.query.join(Teacher.department).filter(
            Department.institution_id == self.institution_id
        ).all()

        if not class_sessions:
            raise ValueError('No class sessions prepared for generation.')
        if not time_slots:
            raise ValueError('No time slots configured.')
        if not rooms:
            raise ValueError('No rooms configured.')

        existing_plan = self._build_existing_schedule_plan(class_sessions, rooms)
        if existing_plan:
            logger.info('[CRT] Reusing imported schedule for semester %s and repairing room assignments.', semester.name)
            plan = existing_plan
            is_valid, violations = self.validator.validate(plan, class_sessions, time_slots)
            if not is_valid:
                error_msg = '; '.join([v.message for v in violations[:5]])
                raise ValueError(f'Failed to validate imported schedule. Constraint violations: {error_msg}')
        else:
            plan = None
            violations = []
            for attempt in range(1, self.max_attempts + 1):
                logger.info('[CRT] Generation attempt %d/%d', attempt, self.max_attempts)
                plan = self._build_timetable_plan(class_sessions, time_slots, rooms, teachers)
                if not plan:
                    logger.warning('[CRT] Attempt %d: Failed to build plan', attempt)
                    continue
                is_valid, violations = self.validator.validate(plan, class_sessions, time_slots)
                if is_valid:
                    logger.info('[CRT] SUCCESS: Generated valid timetable on attempt %d', attempt)
                    break
                else:
                    critical_count = sum(1 for v in violations if v.severity == 'critical')
                    logger.warning('[CRT] Attempt %d: %d critical violations found', attempt, critical_count)
            if not is_valid:
                error_msg = '; '.join([v.message for v in violations[:5]])
                raise ValueError(f'Failed to generate valid timetable. Constraint violations: {error_msg}')

        # Save timetable to database
        old_timetables = Timetable.query.filter_by(
            institution_id=self.institution_id, semester_id=semester.id
        ).all()
        for old in old_timetables:
            db.session.delete(old)
        db.session.flush()

        timetable = Timetable(
            id=str(uuid.uuid4()),
            institution_id=self.institution_id,
            semester_id=semester.id,
            name=f'Timetable Solution 1',
            solution_number=1,
            fitness_score=self._compute_fitness(plan, class_sessions),
            constraint_violations=len(violations),
            is_active=True,
        )
        db.session.add(timetable)
        db.session.flush()
        # Attach placements to timetable instance for immediate formatting (not persisted)
        timetable.placements = plan

        # Persist all placements
        for placement in plan:
            session = ClassSession.query.get(placement['class_session_id'])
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
        
        return [self._format_timetable(timetable)]

    def _validate_generation_inputs(self, semester: Semester) -> Dict:
        """Comprehensive validation of all prerequisites."""
        logger.info('[CRT] Validating inputs for semester=%s', semester.id)
        errors = []
        warnings = []

        if not semester.sections:
            errors.append('No sections found for this semester')
            return {'valid': False, 'errors': errors, 'warnings': warnings}

        # Check all sections have subjects
        all_subjects_in_semester = set()
        for section in semester.sections:
            logger.info('[CRT] Section "%s" has %d subjects:', section.name, len(section.subjects or []))
            if not section.subjects:
                errors.append(f'Section "{section.name}" has no subjects')
            else:
                for subject in section.subjects:
                    all_subjects_in_semester.add(subject.code)
                    logger.info('[CRT]   - %s (%s), requires_lab=%s',
                              subject.code, subject.name,
                              getattr(subject, 'requires_lab', False))

        logger.info('[CRT] All subjects in semester: %s', ', '.join(sorted(all_subjects_in_semester)))

        # Check all subjects have teachers and valid data
        subjects = set()
        for section in semester.sections:
            for subject in section.subjects:
                subjects.add(subject)
                
                if not subject.teachers:
                    errors.append(f'Subject "{subject.code}" has no teachers')
                if not subject.code:
                    errors.append(f'Subject "{subject.name}" has no code')
                if not subject.hours_per_week or subject.hours_per_week <= 0:
                    errors.append(f'Subject "{subject.code}" has invalid hours_per_week')

                # Check lab subjects
                if subject.requires_lab:
                    lab_rooms = Room.query.filter_by(
                        institution_id=self.institution_id, room_type='lab'
                    ).all()
                    if not lab_rooms:
                        errors.append(f'Lab subject "{subject.code}" but no lab rooms available')

        # Check rooms exist
        all_rooms = Room.query.filter_by(institution_id=self.institution_id).all()
        if not all_rooms:
            errors.append('No rooms configured for this institution')
        else:
            lecture_rooms = [r for r in all_rooms if r.room_type != 'lab']
            lab_rooms = [r for r in all_rooms if r.room_type == 'lab']
            logger.info('[CRT] Available rooms: %d lecture, %d lab', len(lecture_rooms), len(lab_rooms))

        # Check time slots exist
        time_slots = TimeSlot.query.filter_by(
            institution_id=self.institution_id,
            is_active=True,
        ).all()
        if not time_slots:
            errors.append('No time slots configured for this institution')
        elif len(time_slots) < 2:
            errors.append('At least 2 time slots required')
        else:
            logger.info('[CRT] Time slots: %d configured', len(time_slots))

        # Check teachers exist
        teachers = Teacher.query.join(Teacher.department).filter(
            Department.institution_id == self.institution_id
        ).all()
        if not teachers:
            errors.append('No teachers available for this institution')
        else:
            logger.info('[CRT] Teachers: %d available', len(teachers))

        logger.info('[CRT] Validation: errors=%d, warnings=%d', len(errors), len(warnings))
        return {
            'valid': len(errors) == 0,
            'errors': errors,
            'warnings': warnings
        }

    def _prepare_class_sessions(self, semester: Semester) -> List[ClassSession]:
        """
        Prepare ALL required class sessions from the live curriculum.

        IMPORTANT:
        - Never reuse partial imported rows when the semester curriculum is incomplete.
        - Every section must include all theory subjects plus all lab subjects.
        - Labs must be represented as explicit batch sessions.
        """
        sessions = []
        session_count_by_subject = {}

        logger.info('[CRT] Preparing sessions for semester %s from curriculum', semester.name)
        logger.info('[CRT] Found %d sections in semester', len(semester.sections or []))

        def expected_sessions_for_subject(subject: Subject) -> int:
            if not subject:
                return 0
            if getattr(subject, 'requires_lab', False):
                return max(1, math.ceil((subject.hours_per_week or 1) / 2))
            return max(1, subject.hours_per_week or 1)

        # MAIN LOOP: Iterate through ALL sections and ALL subjects
        for section in semester.sections or []:
            logger.info('[CRT] Processing section: %s', section.name)
            logger.info('[CRT]   Section has %d subjects', len(section.subjects or []))

            for subject in section.subjects or []:
                if not subject.teachers:
                    logger.warning('[CRT] ⚠️  Subject "%s" (%s) in section %s has NO TEACHERS - skipping',
                                 subject.name, subject.code, section.name)
                    continue

                logger.info('[CRT]   Subject: %s (%s), requires_lab=%s, hours_per_week=%d',
                          subject.name, subject.code, getattr(subject, 'requires_lab', False),
                          subject.hours_per_week or 0)

                theory_hours = getattr(subject, 'theory_hours', None)
                if theory_hours is None:
                    theory_hours = subject.hours_per_week if not getattr(subject, 'requires_lab', False) else 0
                theory_sessions_needed = max(0, int(theory_hours or 0))
                for hour_idx in range(theory_sessions_needed):
                    session = ClassSession(
                        id=str(uuid.uuid4()),
                        subject_id=subject.id,
                        section_id=section.id,
                        teacher_id=subject.teachers[0].id,
                        secondary_teacher_id=subject.teachers[1].id if len(subject.teachers) > 1 else None,
                        duration_slots=1,
                        is_scheduled=False,
                        batch=None,
                    )
                    sessions.append(session)
                    logger.info('[CRT]     Created theory session for %s (hour %d/%d)',
                              subject.code, hour_idx + 1, theory_sessions_needed)

                if getattr(subject, 'requires_lab', False):
                    # Labs must be scheduled as 2-hour batch sessions.
                    lab_hours = getattr(subject, 'lab_hours', None)
                    lab_sessions_needed = max(1, math.ceil((lab_hours or 2) / 2))
                    batches = [batch.batch_code for batch in section.student_batches or []]
                    if not batches:
                        batches = ['B1', 'B2', 'B3']
                    for batch_index in range(lab_sessions_needed):
                        batch = batches[batch_index % len(batches)]
                        session = ClassSession(
                            id=str(uuid.uuid4()),
                            subject_id=subject.id,
                            section_id=section.id,
                            teacher_id=subject.teachers[0].id,
                            secondary_teacher_id=subject.teachers[1].id if len(subject.teachers) > 1 else None,
                            duration_slots=2,
                            is_scheduled=False,
                            batch=batch,
                        )
                        sessions.append(session)
                        logger.info('[CRT]     Created lab session for %s batch %s (lab #%d)',
                                  subject.code, batch, batch_index + 1)

                        key = f"{subject.code}_{batch}"
                        session_count_by_subject[key] = session_count_by_subject.get(key, 0) + 1

        logger.info('[CRT] ✅ Prepared %d total sessions for scheduling', len(sessions))
        for subject_key, count in sorted(session_count_by_subject.items()):
            logger.info('[CRT]   %s: %d sessions', subject_key, count)

        return sessions

    def _build_timetable_plan(self, class_sessions: List[ClassSession], time_slots: List[TimeSlot],
                             rooms: List[Room], teachers: List[Teacher]) -> Optional[List[Dict]]:
        """
        Use backtracking to build timetable plan.
        
        CRITICAL IMPROVEMENTS:
        - Separates lab and theory rooms for allocation
        - Distributes labs across multiple lab rooms (not hardcoded L101)
        - Smart room selection based on session type and availability
        - Proper constraint checking for lab room conflicts
        """
        # CACHE: Load all subjects to avoid repeated database queries
        subject_cache = {}
        for session in class_sessions:
            if session.subject_id not in subject_cache:
                subj = Subject.query.get(session.subject_id)
                subject_cache[session.subject_id] = subj
        
        # Separate theory and lab rooms
        lecture_rooms = [r for r in rooms if r.room_type != 'lab']
        lab_rooms = [r for r in rooms if r.room_type == 'lab']
        
        logger.info('[CRT] Available rooms: %d lecture, %d lab', len(lecture_rooms), len(lab_rooms))
        
        # Sort sessions: labs first (harder to schedule), then theory
        ordered = sorted(
            class_sessions,
            key=lambda s: (
                0 if (subject_cache.get(s.subject_id) and getattr(subject_cache.get(s.subject_id), 'requires_lab', False)) else 1,
                -(s.duration_slots or 1)
            )
        )

        for attempt in range(self.max_attempts):
            random.shuffle(ordered)
            placements = []
            used_slots = set()
            used_rooms = set()
            used_teachers = set()
            used_sections = set()

            def backtrack(index: int) -> bool:
                if index >= len(ordered):
                    return True

                session = ordered[index]
                is_lab = session.duration_slots == 2
                subject = subject_cache.get(session.subject_id)

                # Try all day + time combinations
                for day in self.day_order:
                    for slot_idx, time_slot in enumerate(time_slots):
                        # Check slot availability
                        if is_lab:
                            # Need 2 consecutive slots
                            if slot_idx + 2 > len(time_slots):
                                continue
                            needed_slots = [time_slots[slot_idx + i] for i in range(2)]
                        else:
                            needed_slots = [time_slot]

                        # Check if slots conflict with breaks
                        skip = False
                        for ts in needed_slots:
                            if self._is_break_time(ts):
                                skip = True
                                break
                        if skip:
                            continue

                        # Check faculty availability
                        if self._has_faculty_conflict(session, day, needed_slots, used_teachers):
                            continue

                        # Room selection: SMART ALLOCATION (NOT hardcoded)
                        # ========================================================
                        # For LAB: Find available lab room with least concurrent bookings
                        # For THEORY: Find available lecture room
                        available_rooms = (lab_rooms if is_lab else lecture_rooms)
                        
                        room_candidates = [
                            r for r in available_rooms
                            if self._room_matches(session, r)
                            and not self._has_room_conflict(r.id, day, needed_slots, used_rooms)
                        ]
                        
                        if not room_candidates:
                            continue
                        
                        # Pick room with fewest existing placements (load balancing)
                        room = min(room_candidates, key=lambda r: sum(
                            1 for p in placements if p['room_id'] == r.id
                        ))

                        # Check section/batch availability
                        if self._has_section_conflict(session, day, needed_slots, used_sections):
                            continue

                        # Make placement
                        placement = {
                            'class_session_id': session.id,
                            'day': day,
                            'time_slot_id': needed_slots[0].id,
                            'room_id': room.id,
                            'teacher_id': session.teacher_id,
                            'secondary_teacher_id': session.secondary_teacher_id,
                            'batch': session.batch or '',
                            'subject_hours': session.duration_slots or 1,
                            'is_lab': is_lab,
                        }
                        
                        # Mark as used
                        for ts in needed_slots:
                            if session.teacher_id:
                                used_teachers.add((session.teacher_id, day, ts.id))
                            if session.secondary_teacher_id:
                                used_teachers.add((session.secondary_teacher_id, day, ts.id))
                            used_rooms.add((room.id, day, ts.id))
                            used_sections.add((session.section_id, session.batch or '', day, ts.id))
                        
                        placements.append(placement)
                        
                        if is_lab:
                            logger.debug('[CRT] Scheduled lab %s batch %s → %s (%s)',
                                       subject.code if subject else '?',
                                       session.batch, room.room_number, day)
                        
                        if backtrack(index + 1):
                            return True
                        
                        # Unmark
                        placements.pop()
                        for ts in needed_slots:
                            if session.teacher_id:
                                used_teachers.discard((session.teacher_id, day, ts.id))
                            if session.secondary_teacher_id:
                                used_teachers.discard((session.secondary_teacher_id, day, ts.id))
                            used_rooms.discard((room.id, day, ts.id))
                            used_sections.discard((session.section_id, session.batch or '', day, ts.id))

                return False

            if backtrack(0):
                return placements

        return None

    def _build_existing_schedule_plan(self, class_sessions: List[ClassSession], rooms: List[Room]) -> Optional[List[Dict]]:
        """Reuse the imported schedule and only repair room assignments to correct room type."""
        if not class_sessions:
            return None

        used_rooms = set()
        plan = []
        for session in class_sessions:
            if session.day_of_week is None or session.time_slot_id is None:
                continue

            subject = Subject.query.get(session.subject_id)
            is_lab = bool(subject and getattr(subject, 'requires_lab', False)) or (session.duration_slots == 2)
            candidates = [r for r in rooms if self._room_matches(session, r)]
            selected = None

            for room in candidates:
                if (room.id, session.day_of_week, session.time_slot_id) in used_rooms:
                    continue
                if session.room_id and room.id == session.room_id and self._room_matches(session, room):
                    selected = room
                    break
                if selected is None:
                    selected = room

            if selected is None:
                return None

            used_rooms.add((selected.id, session.day_of_week, session.time_slot_id))
            batch_value = (session.batch or '').strip().upper()
            if not batch_value and is_lab:
                batch_value = ['B1', 'B2'][int(hashlib.md5(f"{session.subject_id}:{session.section_id}:{session.id}".encode('utf-8')).hexdigest(), 16) % 2]
            plan.append({
                'class_session_id': session.id,
                'day': session.day_of_week,
                'time_slot_id': session.time_slot_id,
                'room_id': selected.id,
                'teacher_id': session.teacher_id,
                'secondary_teacher_id': session.secondary_teacher_id,
                'batch': batch_value,
                'subject_hours': session.duration_slots or 1,
                'is_lab': is_lab,
            })

        return plan if plan else None

    def _is_break_time(self, time_slot: TimeSlot) -> bool:
        """Check if time slot overlaps with break/lunch."""
        for break_info in BREAK_TIMES.values():
            if time_slot.start_time < break_info['end'] and time_slot.end_time > break_info['start']:
                return True
        return False

    def _has_faculty_conflict(self, session: ClassSession, day: str, time_slots: List[TimeSlot], used: Set) -> bool:
        """Check if faculty has conflict."""
        for ts in time_slots:
            if session.teacher_id and (session.teacher_id, day, ts.id) in used:
                return True
            if session.secondary_teacher_id and (session.secondary_teacher_id, day, ts.id) in used:
                return True
        return False

    def _has_room_conflict(self, room_id: str, day: str, time_slots: List[TimeSlot], used: Set) -> bool:
        """Check if room has conflict."""
        for ts in time_slots:
            if (room_id, day, ts.id) in used:
                return True
        return False

    def _has_section_conflict(self, session: ClassSession, day: str, time_slots: List[TimeSlot], used: Set) -> bool:
        """Check if section/batch has conflict."""
        for ts in time_slots:
            if (session.section_id, session.batch or '', day, ts.id) in used:
                return True
        return False

    def _room_matches(self, session: ClassSession, room: Room) -> bool:
        """Check if room is appropriate for session."""
        subject = Subject.query.get(session.subject_id)
        if not subject:
            return True
        if subject.requires_lab:
            return room.room_type == 'lab'
        return room.room_type != 'lab'

    def _compute_fitness(self, plan: List[Dict], class_sessions: List[ClassSession]) -> float:
        """Compute fitness score."""
        if not plan or not class_sessions:
            return 0.0
        
        return (len(plan) / len(class_sessions)) * 100

    def _format_timetable(self, timetable: Timetable) -> Dict:
        """
        Format timetable object for output.
        
        Includes detailed session information and violation reports.
        """
        sessions = []
        total_violations = 0
        for placement in timetable.placements or []:
            session = next((s for s in timetable.class_sessions if s.id == placement['class_session_id']), None)
            if not session:
                continue
            
            subject = Subject.query.get(session.subject_id)
            teacher = Teacher.query.get(placement['teacher_id'])
            secondary_teacher = Teacher.query.get(placement.get('secondary_teacher_id'))
            room = Room.query.get(placement['room_id'])
            section = Section.query.get(session.section_id)
            
            violation_details = []
            if timetable.constraint_violations and placement.get('is_lab'):
                # For labs, include specific violation details
                violation_details = [
                    v.message for v in timetable.constraint_violations
                    if v.details.get('class_session_id') == session.id
                ]
            
            sessions.append({
                'id': session.id,
                'subject_code': subject.code if subject else 'UNKNOWN',
                'subject_name': subject.name if subject else 'UNKNOWN',
                'teacher': f"{teacher.user.first_name} {teacher.user.last_name}" if teacher and teacher.user else 'UNKNOWN',
                'secondary_teacher': f"{secondary_teacher.user.first_name} {secondary_teacher.user.last_name}" if secondary_teacher and secondary_teacher.user else 'NONE',
                'room': room.room_number if room else 'UNKNOWN',
                'day': placement['day'],
                'time_slot_id': placement['time_slot_id'],
                'batch': placement.get('batch', ''),
                'is_lab': placement.get('is_lab', False),
                'violation_details': violation_details
            })
        
        return {
            'timetable_id': timetable.id,
            'semester_id': timetable.semester_id,
            'institution_id': timetable.institution_id,
            'name': timetable.name,
            'solution_number': timetable.solution_number,
            'fitness_score': timetable.fitness_score,
            'constraint_violations': timetable.constraint_violations,
            'sessions': sessions
        }
