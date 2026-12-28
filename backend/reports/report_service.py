"""Faculty workload and timetable quality report calculations."""

import io
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
import math

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from constants import BREAK_TIMES, WEEKDAYS
from models.db_models import (
    ClassSession,
    Department,
    Room,
    RoomAvailability,
    Section,
    Semester,
    Teacher,
    TimeSlot,
    Timetable,
    UnavailableSlot,
    User,
    WorkbookImportRecord,
)
from ontology.owl_loader import OWLOntologyLoader


class ReportNotFoundError(LookupError):
    """Raised when a requested institution-scoped report or filter does not exist."""


class ReportFilterError(ValueError):
    """Raised when a report filter is invalid."""


@lru_cache(maxsize=1)
def _ontology_constraints():
    loader = OWLOntologyLoader()
    return {
        "hard": frozenset(item["name"] for item in loader.get_hard_constraints()),
        "soft": frozenset(item["name"] for item in loader.get_soft_constraints()),
    }


def _academic_year(semester):
    if not semester or not semester.start_date or not semester.end_date:
        return None
    return f"{semester.start_date.year}-{semester.end_date.year}"


def _normalize_faculty_name(name):
    return " ".join(str(name or "").strip().split())


def _teacher_name(teacher):
    if not teacher or not teacher.user:
        return "Unknown faculty"
    return _normalize_faculty_name(
        " ".join(
            part for part in (teacher.user.first_name, teacher.user.last_name) if part
        )
    ) or teacher.user.email


def _is_on_leave_during_semester(teacher, semester):
    if not teacher.is_on_leave:
        return False
    if (
        teacher.leave_start_date and teacher.leave_end_date
        and semester and semester.start_date and semester.end_date
    ):
        return (
            teacher.leave_start_date <= semester.end_date
            and teacher.leave_end_date >= semester.start_date
        )
    return True


def _subject_is_project(subject):
    if not subject:
        return False
    code = (subject.code or "").strip().upper()
    name = (subject.name or "").strip().lower()
    if code == "BCS586":
        return True
    return any(token in name for token in ("mini project", "mini-project", "project", "internship", "seminar"))


def _session_is_project(session):
    return _subject_is_project(getattr(session, "subject", None))


def _session_is_lab(session):
    if not session.subject or not session.subject.requires_lab:
        return False
    # Project courses scheduled as single-slot unbatched periods represent supervised project hours.
    if _subject_is_project(session.subject) and (session.duration_slots or 1) < 2 and not (session.batch or "").strip():
        return False
    # For integrated theory+lab subjects, theory sessions have duration_slots=1 and no batch
    if getattr(session.subject, "theory_hours", None):
        return bool((session.duration_slots or 1) >= 2 or (session.batch or "").strip())
    return True


def _load_workbook_faculty_map(institution_id, teachers):
    """Map (subject_code, section_name) -> {teacher_id} from WorkbookImportRecord faculty_subject."""
    by_code = {t.employee_id.strip().upper(): t.id for t in teachers if getattr(t, "employee_id", None)}
    by_name = {}
    for t in teachers:
        if getattr(t, "user", None):
            full = f"{t.user.first_name or ''} {t.user.last_name or ''}".strip().lower()
            if full:
                by_name[full] = t.id

    mapping = defaultdict(set)
    rows = WorkbookImportRecord.query.filter_by(
        institution_id=institution_id,
        sheet_name="faculty_subject",
    ).all()
    for row in rows:
        raw_payload = getattr(row, "payload", None)
        if isinstance(raw_payload, str):
            try:
                raw_payload = json.loads(raw_payload)
            except ValueError:
                raw_payload = {}
        payload = (raw_payload or {}).get("values") or raw_payload or {}
        subj_code = str(payload.get("Subject_Code") or payload.get("subject_code") or "").strip().upper()
        sec_name = str(payload.get("Section") or payload.get("section") or "").strip().upper()
        sec_short = sec_name.split("-")[-1].strip() if "-" in sec_name else sec_name
        fac_code = str(
            payload.get("Faculty_ID")
            or payload.get("Faculty_Code")
            or payload.get("faculty_id")
            or payload.get("faculty_code")
            or ""
        ).strip().upper()
        fac_name = str(payload.get("Faculty_Name") or payload.get("faculty_name") or "").strip().lower()
        tid = by_code.get(fac_code) or by_name.get(fac_name)
        if subj_code and tid:
            mapping[(subj_code, sec_short or sec_name)].add(tid)
            if sec_name and sec_short != sec_name:
                mapping[(subj_code, sec_name)].add(tid)
    return mapping


def _slot_minutes(slot):
    if slot.duration_minutes:
        return int(slot.duration_minutes)
    if slot.start_time and slot.end_time:
        return int(
            (datetime.combine(date.min, slot.end_time)
             - datetime.combine(date.min, slot.start_time)).total_seconds() // 60
        )
    return 0


def _session_timing(session, slots_by_order):
    """Return the scheduled interval and actual teaching minutes for a session."""
    slot = session.time_slot
    if not slot or not slot.start_time or not slot.end_time:
        return None

    duration_slots = max(int(session.duration_slots or 1), 1)
    ordered_slots = slots_by_order.get(session.time_slot.institution_id, [])
    start_index = next(
        (index for index, candidate in enumerate(ordered_slots) if candidate.id == slot.id),
        None,
    )
    block = (
        ordered_slots[start_index:start_index + duration_slots]
        if start_index is not None
        else []
    )
    contiguous = (
        len(block) == duration_slots
        and all(
            left.end_time == right.start_time
            for left, right in zip(block, block[1:])
        )
    )
    configured = start_index is not None

    if contiguous:
        teaching_minutes = sum(_slot_minutes(item) for item in block)
        end_time = block[-1].end_time
    else:
        teaching_minutes = _slot_minutes(slot) * duration_slots
        end_time = (
            datetime.combine(date.min, slot.start_time)
            + timedelta(minutes=teaching_minutes)
        ).time()

    return {
        "start": slot.start_time,
        "end": end_time,
        "minutes": teaching_minutes,
        "duration_slots": duration_slots,
        "contiguous": contiguous,
        "configured": configured,
        "start_slot": slot,
    }


def _overlaps(left, right):
    return (
        left["day"] == right["day"]
        and left["timing"]
        and right["timing"]
        and left["timing"]["start"] < right["timing"]["end"]
        and right["timing"]["start"] < left["timing"]["end"]
    )


def get_report_options(institution_id):
    departments = Department.query.filter_by(institution_id=institution_id).order_by(
        Department.name
    ).all()
    semesters = Semester.query.filter_by(institution_id=institution_id).order_by(
        Semester.start_date.desc(), Semester.name
    ).all()
    timetables = Timetable.query.filter_by(institution_id=institution_id).order_by(
        Timetable.generated_at.desc()
    ).all()

    return {
        "departments": [
            {"id": item.id, "name": item.name, "code": item.code}
            for item in departments
        ],
        "semesters": [
            {
                "id": item.id,
                "name": item.name,
                "semester_number": item.semester_number,
                "academic_year": _academic_year(item),
            }
            for item in semesters
        ],
        "timetables": [
            {
                "id": item.id,
                "name": item.name,
                "semester_id": item.semester_id,
                "semester_name": item.semester.name if item.semester else None,
                "academic_year": _academic_year(item.semester),
                "department_ids": sorted({
                    subject.department_id
                    for section in (item.semester.sections if item.semester else [])
                    for subject in section.subjects
                }),
                "generated_at": item.generated_at.isoformat() if item.generated_at else None,
                "is_active": bool(item.is_active),
            }
            for item in timetables
        ],
    }


def _get_report_context(
    institution_id,
    department_id=None,
    semester_id=None,
    academic_year=None,
    timetable_id=None,
):
    if department_id and not Department.query.filter_by(
        id=department_id, institution_id=institution_id
    ).first():
        raise ReportNotFoundError("Department not found.")
    if semester_id and not Semester.query.filter_by(
        id=semester_id, institution_id=institution_id
    ).first():
        raise ReportNotFoundError("Semester not found.")

    query = Timetable.query.filter_by(institution_id=institution_id)
    if semester_id:
        query = query.filter_by(semester_id=semester_id)
    if timetable_id:
        query = query.filter_by(id=timetable_id)

    candidates = query.order_by(
        Timetable.is_active.desc(), Timetable.generated_at.desc()
    ).all()
    matching = []
    seen_semesters = set()
    for candidate in candidates:
        semester = candidate.semester
        if academic_year and _academic_year(semester) != academic_year:
            continue
        if department_id:
            has_department = any(
                subject.department_id == department_id
                for section in (semester.sections if semester else [])
                for subject in section.subjects
            )
            if not has_department:
                continue
        if timetable_id:
            matching.append(candidate)
            break
        # When no specific timetable_id is requested, include the preferred (active/latest)
        # timetable for each matching semester so workload is never computed from one semester only.
        if candidate.semester_id not in seen_semesters:
            seen_semesters.add(candidate.semester_id)
            matching.append(candidate)
            if semester_id:
                break

    if not matching:
        if timetable_id:
            raise ReportNotFoundError("Generated timetable not found for the selected filters.")
        raise ReportNotFoundError("No generated timetable matches the selected filters.")

    selected = matching[0]
    selected_ids = [item.id for item in matching]
    multi_semester = len(matching) > 1
    semester = selected.semester if not multi_semester else None
    sections = []
    seen_section_ids = set()
    for tt in matching:
        for section in (tt.semester.sections if tt.semester else []):
            if department_id and not any(
                subject.department_id == department_id for subject in section.subjects
            ):
                continue
            if section.id not in seen_section_ids:
                seen_section_ids.add(section.id)
                sections.append(section)
    section_ids = {section.id for section in sections}
    sessions = [
        session
        for session in ClassSession.query.filter(ClassSession.timetable_id.in_(selected_ids)).all()
        if session.section_id in section_ids
        and (not department_id or (
            session.subject and session.subject.department_id == department_id
        ))
    ]

    all_teachers = Teacher.query.join(Teacher.user).filter(
        User.institution_id == institution_id,
        User.role == "teacher",
    ).order_by(User.first_name, User.last_name).all()
    teacher_query = Teacher.query.join(Teacher.user).filter(
        User.institution_id == institution_id,
        User.role == "teacher",
    )
    if department_id:
        teacher_query = teacher_query.filter(Teacher.department_id == department_id)
    teachers = teacher_query.order_by(User.first_name, User.last_name).all()

    slots = TimeSlot.query.filter_by(
        institution_id=institution_id, is_active=True
    ).order_by(TimeSlot.start_time, TimeSlot.slot_order).all()
    referenced_slot_ids = {s.time_slot_id for s in sessions if s.time_slot_id}
    base_slots = [s for s in slots if _slot_minutes(s) <= 75]
    candidate_slots = base_slots if base_slots else slots
    # Prefer slots actually referenced by scheduled sessions when duplicate time windows exist.
    candidate_slots.sort(
        key=lambda s: (
            s.start_time or datetime.min.time(),
            0 if s.id in referenced_slot_ids else 1,
            s.slot_order or 0,
        )
    )
    slots_by_order = defaultdict(list)
    for slot in candidate_slots:
        bucket = slots_by_order[slot.institution_id]
        if not bucket or slot.start_time >= bucket[-1].end_time:
            bucket.append(slot)

    rooms = {
        room.id: room
        for room in Room.query.filter_by(institution_id=institution_id).all()
    }
    department = Department.query.filter_by(
        id=department_id, institution_id=institution_id
    ).first() if department_id else None

    availability_records = defaultdict(list)
    for rec in WorkbookImportRecord.query.filter_by(
        institution_id=institution_id, sheet_name="faculty_availability"
    ).all():
        raw_payload = rec.payload
        if isinstance(raw_payload, str):
            try:
                raw_payload = json.loads(raw_payload)
            except Exception:
                raw_payload = {}
        payload = (raw_payload or {}).get("values") or raw_payload or {}
        fid = str(payload.get("Faculty_ID") or payload.get("faculty_id") or "").strip().upper()
        if fid:
            availability_records[fid].append(payload)

    return {
        "timetable": selected,
        "timetables": matching,
        "multi_semester": multi_semester,
        "semester": semester,
        "sections": sections,
        "section_ids": section_ids,
        "sessions": sessions,
        "teachers": teachers,
        "all_teachers": all_teachers,
        "slots_by_order": slots_by_order,
        "rooms": rooms,
        "availability_records": availability_records,
        "filters": {
            "department_id": department_id,
            "department_name": department.name if department else None,
            "semester_id": semester.id if semester else semester_id,
            "academic_year": _academic_year(semester) if semester else academic_year,
            "timetable_id": None if multi_semester else selected.id,
        },
    }


def _curriculum_hours(section, department_id=None):
    rows = []
    for subject in section.subjects:
        if department_id and subject.department_id != department_id:
            continue
        required_hours = subject.hours_per_week
        if required_hours is None or required_hours < 0:
            continue
        rows.append((subject, float(required_hours)))
    return rows


def _workload_rows(context):
    sessions_by_teacher = defaultdict(list)
    session_timing = {}
    seen_session_ids = set()

    for session in context["sessions"]:
        if session.id in seen_session_ids:
            continue
        seen_session_ids.add(session.id)
        timing = _session_timing(session, context["slots_by_order"])
        session_timing[session.id] = timing
        if not session.is_scheduled or not timing or not session.day_of_week:
            continue
        for teacher_id in {session.teacher_id, session.secondary_teacher_id} - {None}:
            sessions_by_teacher[teacher_id].append(session)

    workload_rows = []
    for teacher in context["teachers"]:
        expected_by_subject = {}
        expected_sections = set()
        for section in context["sections"]:
            for subject, hours in _curriculum_hours(
                section, context["filters"]["department_id"]
            ):
                if subject in teacher.subjects:
                    expected_by_subject[subject.id] = (
                        expected_by_subject.get(subject.id, 0) + hours
                    )
                    expected_sections.add(section.id)

        teacher_sessions = sessions_by_teacher.get(teacher.id, [])
        unique_teacher_sessions = {session.id: session for session in teacher_sessions}
        assigned = list(unique_teacher_sessions.values())
        project_sessions = [session for session in assigned if _session_is_project(session)]
        lab_sessions = [
            session for session in assigned
            if _session_is_lab(session) and not _session_is_project(session)
        ]
        theory_sessions = [
            session for session in assigned
            if not _session_is_lab(session) and not _session_is_project(session)
        ]
        timing_rows = [
            (session, session_timing[session.id])
            for session in assigned
            if session_timing.get(session.id)
        ]
        actual_minutes = sum(timing["minutes"] for _, timing in timing_rows)
        periods = sum(timing["duration_slots"] for _, timing in timing_rows)
        daily_sessions = defaultdict(int)
        for session, _ in timing_rows:
            daily_sessions[session.day_of_week] += 1

        theory_hours = round(sum(
            session_timing[item.id]["minutes"] / 60 for item in theory_sessions
            if session_timing.get(item.id)
        ), 2)
        lab_hours = round(sum(
            session_timing[item.id]["minutes"] / 60 for item in lab_sessions
            if session_timing.get(item.id)
        ), 2)
        project_hours = round(sum(
            session_timing[item.id]["minutes"] / 60 for item in project_sessions
            if session_timing.get(item.id)
        ), 2)

        expected_available = bool(expected_sections or expected_by_subject)
        expected_session_count = 0
        if expected_available:
            for section in context["sections"]:
                for subject, hours in _curriculum_hours(
                    section, context["filters"]["department_id"]
                ):
                    if subject in teacher.subjects:
                        expected_session_count += (
                            max(1, math.ceil(hours / 2))
                            if subject.requires_lab and hours
                            else int(hours)
                        )
        weekly_limit = teacher.max_hours_per_week
        daily_limit = teacher.max_hours_per_day
        configured_min_threshold = getattr(teacher, "min_hours_per_week", None)
        actual_hours = round(theory_hours + lab_hours + project_hours, 2)

        # Availability is determined ONLY from explicit leave, UnavailableSlot, or
        # imported faculty_availability records — never from empty timetable slots.
        on_leave = _is_on_leave_during_semester(teacher, context["semester"])
        emp_code = (teacher.employee_id or "").strip().upper()
        avail_rows = context.get("availability_records", {}).get(emp_code, [])
        non_available_rows = [
            row for row in avail_rows
            if str(row.get("Status") or row.get("status") or "").strip().lower() not in ("", "available")
        ]
        if on_leave:
            availability_status = "Unavailable"
            availability_detail = "Marked on leave during timetable period."
        elif teacher.unavailable_slots:
            availability_status = "Unavailable"
            availability_detail = "; ".join(
                f"{slot.day_of_week} {slot.start_time.strftime('%H:%M')}-{slot.end_time.strftime('%H:%M')}"
                for slot in teacher.unavailable_slots
            )
        elif non_available_rows:
            availability_status = "Unavailable"
            availability_detail = "; ".join(
                f"{r.get('Day', '')} {r.get('Start_Time', '')}-{r.get('End_Time', '')} ({r.get('Status', '')})".strip()
                for r in non_available_rows
            )
        elif avail_rows:
            availability_status = "Available"
            availability_detail = "Documented available in faculty availability dataset (empty slots are Free / No Class Assigned)."
        else:
            availability_status = "Availability data not provided"
            availability_detail = "No explicit availability or unavailability data supplied; empty slots indicate Free / No Class Assigned."

        # The configured maximum is the workload reference when a faculty
        # record has no separate minimum threshold.
        if weekly_limit is None or weekly_limit <= 0:
            status = "Cannot determine — workload threshold not provided."
            workload_calculation = (
                f"{actual_hours:g}h total ({theory_hours:g}h theory + {lab_hours:g}h lab + "
                f"{project_hours:g}h project); configured maximum weekly workload not provided"
            )
        elif actual_hours > weekly_limit:
            status = "Overloaded"
            workload_calculation = (
                f"{actual_hours:g}h > {weekly_limit}h configured weekly maximum "
                f"({theory_hours:g}h theory + {lab_hours:g}h lab + {project_hours:g}h project)"
            )
        elif actual_hours < weekly_limit:
            status = "Underloaded"
            workload_calculation = (
                f"{actual_hours:g}h < {weekly_limit}h configured weekly maximum "
                f"({theory_hours:g}h theory + {lab_hours:g}h lab + {project_hours:g}h project)"
            )
        else:
            status = "Normal Load"
            workload_calculation = (
                f"{actual_hours:g}h matches configured weekly maximum {weekly_limit}h "
                f"({theory_hours:g}h theory + {lab_hours:g}h lab + {project_hours:g}h project)"
            )

        subject_ids = {
            session.subject_id for session in assigned if session.subject_id
        }
        section_ids = {
            session.section_id for session in assigned if session.section_id
        }
        subject_details = {
            subject.id: {"id": subject.id, "code": subject.code, "name": subject.name}
            for session in assigned
            if (subject := session.subject) is not None
        }
        section_details = {
            section.id: {"id": section.id, "name": section.name}
            for session in assigned
            if (section := session.section) is not None
        }
        for section in context["sections"]:
            if section.id in expected_sections:
                section_details[section.id] = {"id": section.id, "name": section.name}
        for subject in teacher.subjects:
            if subject.id in expected_by_subject:
                subject_details[subject.id] = {
                    "id": subject.id, "code": subject.code, "name": subject.name
                }

        daily_timetable = []
        for session, timing in sorted(
            timing_rows,
            key=lambda row: (WEEKDAYS.index(row[0].day_of_week)
                             if row[0].day_of_week in WEEKDAYS else 99,
                             row[1]["start"]),
        ):
            daily_timetable.append({
                "session_id": session.id,
                "day": session.day_of_week,
                "start_time": timing["start"].strftime("%H:%M"),
                "end_time": timing["end"].strftime("%H:%M"),
                "subject": session.subject.name if session.subject else None,
                "subject_code": session.subject.code if session.subject else None,
                "section": session.section.name if session.section else None,
                "room": None if _session_is_lab(session) else (session.room.room_number if session.room else None),
                "is_lab": _session_is_lab(session),
                "is_project": _session_is_project(session),
                "batch": (session.batch or "").strip() or "-",
            })

        t_name = _teacher_name(teacher)
        designation = (getattr(teacher, "designation", None) or "").strip()
        if not designation:
            designation = "Professor" if t_name.lower().startswith("dr.") else "Assistant Professor"

        workload_rows.append({
            "faculty_id": teacher.id,
            "employee_id": teacher.employee_id,
            "email": teacher.user.email if teacher.user else None,
            "phone": teacher.phone,
            "faculty_name": t_name,
            "designation": designation,
            "department_id": teacher.department_id,
            "department": teacher.department.name if teacher.department else None,
            "department_code": teacher.department.code if teacher.department else None,
            "lab_capability": any(s.requires_lab for s in (teacher.subjects or [])),
            "is_active": bool(teacher.user and teacher.user.is_active and not teacher.is_on_leave),
            "assigned_batches": sorted({(s.batch or "").strip() for s in assigned if (s.batch or "").strip()}),
            "available_hours_per_week": (
                round(max(0.0, weekly_limit - actual_hours), 2)
                if weekly_limit is not None and weekly_limit > 0 else None
            ),
            "expected_hours_per_week": (
                weekly_limit if weekly_limit is not None and weekly_limit > 0 else None
            ),
            "minimum_hours_per_week": configured_min_threshold,
            "configured_minimum_hours_per_week": configured_min_threshold,
            "maximum_hours_per_week": weekly_limit,
            "maximum_hours_per_day": daily_limit,
            "is_on_leave": bool(teacher.is_on_leave),
            "is_on_leave_during_timetable": _is_on_leave_during_semester(
                teacher, context["semester"]
            ),
            "leave_start_date": (
                teacher.leave_start_date.isoformat() if teacher.leave_start_date else None
            ),
            "leave_end_date": (
                teacher.leave_end_date.isoformat() if teacher.leave_end_date else None
            ),
            "unavailable_slots": [
                {
                    "day": slot.day_of_week,
                    "start_time": slot.start_time.strftime("%H:%M"),
                    "end_time": slot.end_time.strftime("%H:%M"),
                    "reason": slot.reason,
                }
                for slot in teacher.unavailable_slots
            ],
            "actual_hours_per_week": round(actual_hours, 2),
            "expected_sessions_per_week": (
                expected_session_count if expected_available else None
            ),
            "theory_sessions": len(theory_sessions),
            "lab_sessions": len(lab_sessions),
            "project_sessions": len(project_sessions),
            "teaching_periods": periods,
            "theory_hours": theory_hours,
            "lab_hours": lab_hours,
            "project_hours": project_hours,
            "sections_handled": len(section_ids),
            "subjects_handled": len(subject_ids),
            "working_days": len(daily_sessions),
            "maximum_sessions_in_one_day": max(daily_sessions.values(), default=0),
            "remaining_expected_hours": (
                round(weekly_limit - actual_hours, 2)
                if weekly_limit is not None and weekly_limit > 0 else None
            ),
            "workload_difference": (
                round(weekly_limit - actual_hours, 2)
                if weekly_limit is not None and weekly_limit > 0 else None
            ),
            "workload_difference_hours": (
                round(weekly_limit - actual_hours, 2)
                if weekly_limit is not None and weekly_limit > 0 else None
            ),
            "unassigned_workload_hours": (
                round(max(0, weekly_limit - actual_hours), 2)
                if weekly_limit is not None and weekly_limit > 0 else None
            ),
            "remaining_workload_hours": (
                round(max(0, weekly_limit - actual_hours), 2)
                if weekly_limit is not None and weekly_limit > 0 else None
            ),
            "excess_workload_hours": (
                round(max(0, actual_hours - weekly_limit), 2)
                if weekly_limit is not None and weekly_limit > 0 else None
            ),
            "availability_status": availability_status,
            "availability_detail": availability_detail,
            "workload_status": status,
            "workload_calculation": workload_calculation,
            "assigned_subjects": sorted(subject_details.values(), key=lambda item: item["name"]),
            "assigned_sections": sorted(section_details.values(), key=lambda item: item["name"]),
            "daily_timetable": daily_timetable,
            "scheduled_session_ids": sorted(unique_teacher_sessions),
        })

    return workload_rows, session_timing


def _constraint_entry(name, category, total, passed, failed, details=None):
    pct = round((passed / total) * 100, 2) if total else None
    return {
        "constraint": name,
        "category": category,
        "total_checks": total,
        "passed": passed,
        "failed": failed,
        "satisfaction_pct": pct,
        "status": ("N/A" if not total else "PASS" if not failed else "FAIL"),
        "details": details or "",
    }


def _violation(
    constraint,
    category,
    explanation,
    recommended_correction,
    session=None,
    conflicting_session=None,
    teacher=None,
    room=None,
):
    time_label = None
    if session and session.time_slot:
        end_time = (
            datetime.combine(date.min, session.time_slot.start_time)
            + timedelta(
                minutes=_slot_minutes(session.time_slot)
                * max(int(session.duration_slots or 1), 1)
            )
        ).time()
        time_label = (
            f"{session.time_slot.start_time.strftime('%H:%M')} - "
            f"{end_time.strftime('%H:%M')}"
        )
    return {
        "id": f"{constraint}:{session.id if session else 'report'}:"
               f"{conflicting_session.id if conflicting_session else ''}",
        "constraint": constraint,
        "category": category,
        "faculty": _teacher_name(teacher) if teacher else None,
        "faculty_id": teacher.id if teacher else None,
        "subject": session.subject.name if session and session.subject else None,
        "subject_code": session.subject.code if session and session.subject else None,
        "section": session.section.name if session and session.section else None,
        "room": room.room_number if room else (
            session.room.room_number if session and session.room else None
        ),
        "day": session.day_of_week if session else None,
        "time_slot": time_label,
        "session_id": session.id if session else None,
        "conflicting_session_id": (
            conflicting_session.id if conflicting_session else None
        ),
        "explanation": explanation,
        "recommended_correction": recommended_correction,
    }


def build_timetable_accuracy_report(
    context,
    workload_rows=None,
    hard_weight=0.8,
    soft_weight=0.2,
):
    if workload_rows is None:
        workload_rows, session_timing = _workload_rows(context)
    else:
        _, session_timing = _workload_rows(context)

    sessions = context["sessions"]
    ontology_constraints = _ontology_constraints()
    unique_sessions = {session.id: session for session in sessions}.values()
    unique_sessions = list(unique_sessions)
    scheduled = [
        session for session in unique_sessions
        if session.is_scheduled and session.day_of_week
        and session_timing.get(session.id)
    ]
    placements = [
        {
            "session": session,
            "day": session.day_of_week,
            "timing": session_timing[session.id],
        }
        for session in scheduled
    ]
    checks = []
    violations = []

    def add_check(name, category, passed):
        counts = check_counts[name]
        counts[0] += 1
        counts[1] += int(bool(passed))
        counts[2] += int(not passed)

    check_counts = defaultdict(lambda: [0, 0, 0])

    def add_violation(item):
        violations.append(item)

    assigned_by_teacher = defaultdict(list)
    by_room = defaultdict(list)
    by_section = defaultdict(list)
    by_teacher_day = defaultdict(list)
    by_teacher = defaultdict(list)

    for placement in placements:
        session = placement["session"]
        if session.teacher_id:
            assigned_by_teacher[session.teacher_id].append(placement)
            by_teacher_day[(session.teacher_id, session.day_of_week)].append(placement)
            by_teacher[session.teacher_id].append(placement)
        if session.secondary_teacher_id:
            assigned_by_teacher[session.secondary_teacher_id].append(placement)
            by_teacher_day[(session.secondary_teacher_id, session.day_of_week)].append(placement)
            by_teacher[session.secondary_teacher_id].append(placement)
        if session.room_id:
            by_room[session.room_id].append(placement)
        if session.section_id:
            by_section[session.section_id].append(placement)

    # One pass/fail check per scheduled assignment; report each exact collision once.
    for key, rows in assigned_by_teacher.items():
        if "NoTeacherConflict" not in ontology_constraints["hard"]:
            break
        teacher = next((item for item in context["teachers"] if item.id == key), None)
        failed_sessions = set()
        for index, left in enumerate(rows):
            for right in rows[index + 1:]:
                if left["session"].id != right["session"].id and _overlaps(left, right):
                    failed_sessions.update((left["session"].id, right["session"].id))
                    add_violation(_violation(
                        "Faculty conflict", "Hard",
                        f"{_teacher_name(teacher)} is assigned to overlapping sessions "
                        f"{left['session'].id} and {right['session'].id}.",
                        "Move one session to a non-overlapping time or assign an available faculty member.",
                        left["session"], right["session"], teacher=teacher,
                    ))
        for row in rows:
            add_check("Faculty conflict", "Hard", row["session"].id not in failed_sessions)

    for room_id, rows in by_room.items():
        if "NoRoomConflict" not in ontology_constraints["hard"]:
            break
        failed_sessions = set()
        room = context["rooms"].get(room_id)
        for index, left in enumerate(rows):
            for right in rows[index + 1:]:
                if left["session"].id != right["session"].id and _overlaps(left, right):
                    failed_sessions.update((left["session"].id, right["session"].id))
                    add_violation(_violation(
                        "Room conflict", "Hard",
                        f"Room {room.room_number if room else room_id} is assigned to "
                        f"overlapping sessions {left['session'].id} and {right['session'].id}.",
                        "Move one session to another available room or time slot.",
                        left["session"], right["session"], room=room,
                    ))
        for row in rows:
            add_check("Room conflict", "Hard", row["session"].id not in failed_sessions)

    for section_id, rows in by_section.items():
        if "NoSectionConflict" not in ontology_constraints["hard"]:
            break
        failed_sessions = set()
        for index, left in enumerate(rows):
            for right in rows[index + 1:]:
                if left["session"].id == right["session"].id or not _overlaps(left, right):
                    continue
                left_batch = (left["session"].batch or "").strip().casefold()
                right_batch = (right["session"].batch or "").strip().casefold()
                separate_lab_batches = (
                    _session_is_lab(left["session"])
                    and _session_is_lab(right["session"])
                    and left_batch and right_batch and left_batch != right_batch
                )
                if separate_lab_batches:
                    continue
                failed_sessions.update((left["session"].id, right["session"].id))
                add_violation(_violation(
                    "Section conflict", "Hard",
                    f"Section {left['session'].section.name if left['session'].section else section_id} "
                    f"has overlapping sessions {left['session'].id} and {right['session'].id}.",
                    "Reschedule one session; concurrent lab batches are permitted only when "
                    "they are explicitly identified as different batches.",
                    left["session"], right["session"],
                ))
        for row in rows:
            add_check("Section conflict", "Hard", row["session"].id not in failed_sessions)

    teacher_by_id = {
        teacher.id: teacher for teacher in context.get("all_teachers", context["teachers"])
    }
    workbook_faculty_map = _load_workbook_faculty_map(
        context["timetable"].institution_id,
        teacher_by_id.values(),
    )
    active_slot_ids = {
        slot.id
        for slots in context["slots_by_order"].values()
        for slot in slots
    }
    unavailable_by_teacher = defaultdict(list)
    for slot in UnavailableSlot.query.join(Teacher).join(Teacher.user).filter(
        User.institution_id == context["timetable"].institution_id
    ).all():
        unavailable_by_teacher[slot.teacher_id].append(slot)
    room_availability = defaultdict(list)
    for availability in RoomAvailability.query.join(Room).filter(
        Room.institution_id == context["timetable"].institution_id
    ).all():
        room_availability[availability.room_id].append(availability)

    for placement in placements:
        session = placement["session"]
        timing = placement["timing"]
        room = context["rooms"].get(session.room_id)

        configured_slot = (
            timing["configured"]
            and timing["start_slot"].id in active_slot_ids
            and timing["start_slot"].institution_id == context["timetable"].institution_id
        )
        add_check("Configured time slot", "Hard", configured_slot)
        if not configured_slot:
            add_violation(_violation(
                "Configured time slot", "Hard",
                "The session references a time slot that is not active and configured for this institution.",
                "Assign an active time slot belonging to this institution.",
                session,
            ))

        if not session.room_id or not room:
            add_check("Room assignment", "Hard", False)
            add_violation(_violation(
                "Room assignment", "Hard",
                "The scheduled session has no valid room assigned.",
                "Assign an institution room that is available for this time and session type.",
                session, room=room,
            ))
        else:
            add_check("Room assignment", "Hard", True)

        if session.subject and room:
            if "RoomTypeConstraint" in ontology_constraints["hard"]:
                needs_lab_room = _session_is_lab(session)
                room_type_ok = (
                    room.room_type == "lab"
                    if needs_lab_room
                    else room.room_type != "lab"
                )
                add_check("Room type", "Hard", room_type_ok)
                if not room_type_ok:
                    add_violation(_violation(
                        "Room type", "Hard",
                        f"Subject {session.subject.code} requires "
                        f"{'a laboratory' if needs_lab_room else 'a non-laboratory room'}, "
                        f"but room {room.room_number} is type {room.room_type}.",
                        "Assign a room whose configured type matches the subject requirement.",
                        session, room=room,
                    ))

            if session.section and "RoomCapacityConstraint" in ontology_constraints["hard"]:
                effective_students = session.section.student_count or 0
                if _session_is_lab(session) and (session.batch or "").strip():
                    num_batches = len(session.section.student_batches) if session.section.student_batches else 3
                    effective_students = math.ceil(effective_students / max(1, num_batches))
                capacity_ok = room.capacity >= effective_students
                add_check("Room capacity", "Hard", capacity_ok)
                if not capacity_ok:
                    add_violation(_violation(
                        "Room capacity", "Hard",
                        f"Room {room.room_number} holds {room.capacity} students, below "
                        f"required capacity {effective_students}.",
                        "Assign a room with capacity at least equal to the section or batch size.",
                        session, room=room,
                    ))

            configured_availability = [
                item for item in room_availability.get(room.id, [])
                if item.day_of_week.casefold() == (session.day_of_week or "").casefold()
            ]
            if configured_availability:
                room_available = all(item.is_available for item in configured_availability)
                add_check("Room availability", "Hard", room_available)
                if not room_available:
                    add_violation(_violation(
                        "Room availability", "Hard",
                        f"Room {room.room_number} is configured as unavailable on {session.day_of_week}.",
                        "Choose an available room or update the room availability configuration.",
                        session, room=room,
                    ))

        if session.day_of_week not in WEEKDAYS:
            add_check("Working day", "Hard", False)
            add_violation(_violation(
                "Working day", "Hard",
                f"The session is scheduled on {session.day_of_week}, which is not an enabled "
                f"working day ({', '.join(WEEKDAYS)}).",
                "Move the session to a configured working day.",
                session,
            ))
        else:
            add_check("Working day", "Hard", True)

        overlaps_break = any(
            timing["start"] < rule["end"] and timing["end"] > rule["start"]
            for rule in BREAK_TIMES.values()
        )
        add_check("Break periods", "Hard", not overlaps_break)
        if overlaps_break:
            add_violation(_violation(
                "Break periods", "Hard",
                "The session overlaps a configured break or lunch period.",
                "Move the session so its full duration falls outside configured breaks.",
                session,
            ))

        if _session_is_lab(session):
            lab_ok = (
                timing["duration_slots"] >= 2
                and timing["contiguous"]
                and bool((session.batch or "").strip())
                and room is not None
                and room.room_type == "lab"
            )
            add_check("Lab duration and room", "Hard", lab_ok)
            if not lab_ok:
                reason = (
                    "The lab must occupy at least two consecutive configured slots, have a batch, "
                    "and use a lab room; "
                    f"this record has {timing['duration_slots']} slot(s)"
                    + (" and its slots are not consecutive." if not timing["contiguous"] else ".")
                )
                add_violation(_violation(
                    "Lab duration and room", "Hard", reason,
                    "Assign the lab to a suitable laboratory for at least two consecutive time slots.",
                    session, room=room,
                ))

        for teacher_id in {session.teacher_id, session.secondary_teacher_id} - {None}:
            teacher = teacher_by_id.get(teacher_id)
            if not teacher:
                add_check("Faculty assignment", "Hard", False)
                add_violation(_violation(
                    "Faculty assignment", "Hard",
                    f"Faculty record {teacher_id} is unavailable in this institution.",
                    "Assign an active faculty member belonging to this institution.",
                    session,
                ))
                continue
            if session.subject and getattr(session.subject, "teachers", None):
                qualified = any(item.id == session.subject_id for item in teacher.subjects)
            elif session.subject:
                sec_name = (session.section.name or "").strip().upper() if session.section else ""
                sec_short = sec_name.split("-")[-1].strip() if "-" in sec_name else sec_name
                code = (session.subject.code or "").strip().upper()
                allowed_ids = (
                    workbook_faculty_map.get((code, sec_name), set())
                    | workbook_faculty_map.get((code, sec_short), set())
                    | workbook_faculty_map.get((code, ""), set())
                )
                qualified = teacher.id in allowed_ids
            else:
                qualified = False
            add_check("Faculty subject allocation", "Hard", qualified)
            if not qualified:
                add_violation(_violation(
                    "Faculty subject allocation", "Hard",
                    f"{_teacher_name(teacher)} is assigned to {session.subject.code if session.subject else 'the session subject'} "
                    "but is not allocated to teach that subject.",
                    "Assign a faculty member linked to the subject in the faculty-subject allocation.",
                    session, teacher=teacher,
                ))
            if "TeacherAvailabilityConstraint" in ontology_constraints["hard"]:
                available = not _is_on_leave_during_semester(
                    teacher, context["semester"]
                )
                if available:
                    for unavailable in unavailable_by_teacher.get(teacher_id, []):
                        if (
                            unavailable.day_of_week.casefold() == session.day_of_week.casefold()
                            and timing["start"] < unavailable.end_time
                            and timing["end"] > unavailable.start_time
                        ):
                            available = False
                            break
                add_check("Faculty availability", "Hard", available)
                if not available:
                    add_violation(_violation(
                        "Faculty availability", "Hard",
                        f"{_teacher_name(teacher)} is on leave or unavailable during this session.",
                        "Reschedule the session or assign an available faculty member.",
                        session, teacher=teacher,
                    ))

    theory_faculty_by_subject_section = defaultdict(set)
    theory_rows_by_subject_section = defaultdict(list)
    for placement in placements:
        session = placement["session"]
        if not _session_is_lab(session) and session.subject_id and session.section_id:
            theory_faculty_by_subject_section[
                (session.subject_id, session.section_id)
            ].add(session.teacher_id)
            theory_rows_by_subject_section[
                (session.subject_id, session.section_id)
            ].append(session)
    for key, faculty_ids in theory_faculty_by_subject_section.items():
        assigned_faculty = {item for item in faculty_ids if item}
        consistent = len(assigned_faculty) <= 1
        add_check("Consistent theory faculty allocation", "Hard", consistent)
        if not consistent:
            rows = theory_rows_by_subject_section[key]
            add_violation(_violation(
                "Consistent theory faculty allocation", "Hard",
                f"{rows[0].subject.code if rows[0].subject else 'Subject'} in "
                f"{rows[0].section.name if rows[0].section else 'section'} is assigned to "
                "multiple primary faculty members during the selected timetable.",
                "Use one primary faculty allocation for the subject and section, or model the distinct allocation explicitly.",
                rows[0],
                rows[1] if len(rows) > 1 else None,
            ))

    # Missing room/faculty assignments are still applicable failures even though they
    # cannot be grouped into the scheduled conflict scans above.
    for session in unique_sessions:
        if not session.is_scheduled or not session.day_of_week or not session_timing.get(session.id):
            add_check("Session coverage", "Hard", False)
            add_violation(_violation(
                "Session coverage", "Hard",
                "A session belonging to this timetable is not fully scheduled.",
                "Assign a working day, time slot, room, and faculty member, then regenerate or repair the timetable.",
                session,
            ))
            continue
        if not session.teacher_id:
            add_check("Faculty assignment", "Hard", False)
            add_violation(_violation(
                "Faculty assignment", "Hard",
                "The scheduled session has no primary faculty assignment.",
                "Assign a faculty member qualified for this subject.",
                session,
            ))

    # Teacher workload checks are evaluated for each configured faculty/day and faculty/week.
    workload_by_id = {row["faculty_id"]: row for row in workload_rows}
    for teacher in context["teachers"]:
        row = workload_by_id[teacher.id]
        teacher_placements = by_teacher.get(teacher.id, [])
        if teacher.max_hours_per_week is not None:
            hours = row["actual_hours_per_week"]
            ok = hours <= teacher.max_hours_per_week
            add_check("Maximum weekly faculty hours", "Hard", ok)
            if not ok:
                add_violation(_violation(
                    "Maximum weekly faculty hours", "Hard",
                    f"{_teacher_name(teacher)} has {hours:g} scheduled hours, exceeding the "
                    f"configured weekly limit of {teacher.max_hours_per_week}.",
                    "Move sessions to another qualified faculty member or revise the allocation.",
                    teacher=teacher,
                ))
        if teacher.max_hours_per_day is not None:
            hours_by_day = defaultdict(float)
            for placement in teacher_placements:
                hours_by_day[placement["day"]] += placement["timing"]["minutes"] / 60
            for day, hours in hours_by_day.items():
                ok = hours <= teacher.max_hours_per_day
                add_check("Maximum daily faculty hours", "Hard", ok)
                if not ok:
                    sample = next(
                        (item["session"] for item in teacher_placements if item["day"] == day),
                        None,
                    )
                    add_violation(_violation(
                        "Maximum daily faculty hours", "Hard",
                        f"{_teacher_name(teacher)} has {hours:g} scheduled hours on {day}, "
                        f"exceeding the configured daily limit of {teacher.max_hours_per_day}.",
                        "Move one or more sessions to another day or qualified faculty member.",
                        sample, teacher=teacher,
                    ))

    # Curriculum requirements are evaluated from the selected semester's section-subject map.
    actual_by_subject_section = defaultdict(lambda: {"hours": 0.0, "sessions": 0})
    for placement in placements:
        session = placement["session"]
        if session.subject_id and session.section_id:
            item = actual_by_subject_section[(session.subject_id, session.section_id)]
            item["hours"] += placement["timing"]["minutes"] / 60
            item["sessions"] += 1

    missing_required_sessions = False
    for section in context["sections"]:
        for subject, required_hours in _curriculum_hours(
            section, context["filters"]["department_id"]
        ):
            actual = actual_by_subject_section[(subject.id, section.id)]
            meets_hours = actual["hours"] >= required_hours
            add_check("Subject weekly hours", "Hard", meets_hours)
            if not meets_hours:
                missing_required_sessions = True
                example = next(
                    (session for session in unique_sessions
                     if session.section_id == section.id and session.subject_id == subject.id),
                    None,
                )
                add_violation(_violation(
                    "Subject weekly hours", "Hard",
                    f"{subject.code} requires {required_hours:g} hours per week for "
                    f"section {section.name}, but the selected timetable contains "
                    f"{actual['hours']:g} scheduled hours.",
                    "Schedule the missing required subject hours in the selected timetable.",
                    example,
                ))
            if subject.requires_lab and not _subject_is_project(subject):
                required_lab_sessions = max(1, int((required_hours + 1) // 2)) if required_hours else 0
                actual_lab_sessions = sum(
                    1 for session in unique_sessions
                    if session.section_id == section.id
                    and session.subject_id == subject.id
                    and _session_is_lab(session)
                    and session.is_scheduled
                )
                enough_labs = actual_lab_sessions >= required_lab_sessions
                add_check("Required lab sessions", "Hard", enough_labs)
                if not enough_labs:
                    missing_required_sessions = True
                    add_violation(_violation(
                        "Required lab sessions", "Hard",
                        f"{subject.code} requires {required_lab_sessions} lab session(s) for "
                        f"section {section.name}, but {actual_lab_sessions} are scheduled.",
                        "Schedule the missing laboratory block(s) for the required section and batch allocation.",
                        next((session for session in unique_sessions
                              if session.section_id == section.id
                              and session.subject_id == subject.id), None),
                    ))

    # Soft constraints are evaluated only where the ontology and stored preferences
    # define them. The 80% workload comfort threshold matches OntologyEngine.
    soft_counts = defaultdict(lambda: [0, 0, 0])

    def add_soft_check(name, passed):
        counts = soft_counts[name]
        counts[0] += 1
        counts[1] += int(bool(passed))
        counts[2] += int(not passed)

    for teacher in context["teachers"]:
        teacher_placements = by_teacher.get(teacher.id, [])
        if (
            "BalancedWorkloadConstraint" in ontology_constraints["soft"]
            and teacher.max_hours_per_week is not None
            and teacher.max_hours_per_week > 0
        ):
            actual_hours = workload_by_id[teacher.id]["actual_hours_per_week"]
            comfort_limit = teacher.max_hours_per_week * 0.8
            add_soft_check("Balanced faculty workload", actual_hours <= comfort_limit)

        preference_configured = (
            "PreferenceConstraint" in ontology_constraints["soft"]
            and (
            teacher.prefers_morning is not None or teacher.prefers_evening is not None
            )
        )
        if preference_configured:
            for placement in teacher_placements:
                morning = placement["timing"]["start"].hour < 12
                satisfied = (
                    teacher.prefers_morning if morning else teacher.prefers_evening
                )
                add_soft_check("Faculty time preference", bool(satisfied))

    soft_names = ["Balanced faculty workload", "Faculty time preference"]
    for name in soft_names:
        total, passed, failed = soft_counts[name]
        checks.append(_constraint_entry(name, "Soft", total, passed, failed))
    for name, (total, passed, failed) in check_counts.items():
        checks.append(_constraint_entry(name, "Hard", total, passed, failed))

    hard_totals = [item for item in checks if item["category"] == "Hard"]
    soft_totals = [item for item in checks if item["category"] == "Soft"]
    total_hard = sum(item["total_checks"] for item in hard_totals)
    passed_hard = sum(item["passed"] for item in hard_totals)
    failed_hard = sum(item["failed"] for item in hard_totals)
    total_soft = sum(item["total_checks"] for item in soft_totals)
    passed_soft = sum(item["passed"] for item in soft_totals)
    hard_pct = round(passed_hard * 100 / total_hard, 2) if total_hard else None
    soft_pct = round(passed_soft * 100 / total_soft, 2) if total_soft else None

    score = None
    score_formula = "Not calculated: no applicable hard constraint checks."
    if hard_pct is not None:
        if soft_pct is None:
            score = hard_pct
            score_formula = "Hard compliance only; no configured soft checks were applicable."
        else:
            weight_total = hard_weight + soft_weight
            if weight_total > 0:
                score = round(
                    (hard_pct * hard_weight + soft_pct * soft_weight) / weight_total,
                    2,
                )
                score_formula = (
                    f"({hard_pct:g} x {hard_weight:g} + {soft_pct:g} x {soft_weight:g}) "
                    f"/ {weight_total:g}"
                )

    missing_placement = any(
        not session.is_scheduled or not session.day_of_week
        or not session_timing.get(session.id)
        for session in unique_sessions
    )
    status = (
        "INCOMPLETE" if missing_placement or missing_required_sessions
        else "INVALID" if failed_hard
        else "VALID" if total_hard
        else "INCOMPLETE"
    )
    violations.sort(key=lambda item: (item["category"], item["constraint"], item["id"]))
    scheduled_hours = sum(item["timing"]["minutes"] for item in placements) / 60
    lab_sessions = [item["session"] for item in placements if _session_is_lab(item["session"])]
    theory_sessions = [item["session"] for item in placements if not _session_is_lab(item["session"])]

    subject_freq_map = {}
    for item in placements:
        sess = item["session"]
        subj = sess.subject
        code = subj.code if subj else "UNKNOWN"
        if code not in subject_freq_map:
            subject_freq_map[code] = {
                "subject_code": code,
                "subject_name": subj.name if subj else code,
                "theory_sessions": 0,
                "lab_sessions": 0,
                "total_hours": 0.0,
            }
        entry = subject_freq_map[code]
        if _session_is_lab(sess):
            entry["lab_sessions"] += 1
        else:
            entry["theory_sessions"] += 1
        entry["total_hours"] = round(entry["total_hours"] + item["timing"]["minutes"] / 60, 2)
    subject_frequencies = sorted(
        subject_freq_map.values(), key=lambda x: (-x["total_hours"], x["subject_code"])
    )

    timetable_meta = {
        "id": None if context.get("multi_semester") else context["timetable"].id,
        "name": (
            f"All Active Timetables ({', '.join(t.semester.name for t in context['timetables'] if t.semester)})"
            if context.get("multi_semester")
            else context["timetable"].name
        ),
        "semester_id": context["semester"].id if context["semester"] else None,
        "semester": (
            "All Semesters"
            if context.get("multi_semester")
            else (context["semester"].name if context["semester"] else None)
        ),
        "academic_year": _academic_year(context["semester"] or context["timetable"].semester),
        "generated_at": (
            context["timetable"].generated_at.isoformat()
            if context["timetable"].generated_at else None
        ),
    }

    return {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "filters": context["filters"],
        "timetable": timetable_meta,
        "summary": {
            "total_scheduled_sessions": len(placements),
            "total_theory_sessions": len(theory_sessions),
            "total_lab_sessions": len(lab_sessions),
            "total_teaching_hours": round(scheduled_hours, 2),
            "total_hard_checks": total_hard,
            "passed_hard_checks": passed_hard,
            "failed_hard_checks": failed_hard,
            "hard_compliance_pct": hard_pct,
            "soft_satisfaction_pct": soft_pct,
            "overall_quality_score": score,
            "score_formula": score_formula,
            "validation_status": status,
        },
        "constraint_checks": sorted(
            checks, key=lambda item: (item["category"], item["constraint"])
        ),
        "ontology_constraints": {
            "hard": sorted(ontology_constraints["hard"]),
            "soft": sorted(ontology_constraints["soft"]),
        },
        "subject_frequencies": subject_frequencies,
        "violations": violations,
        "unsupported_constraints": [
            "Designation, attendance/completion, institution opening hours, configurable "
            "subject daily limits, subject-specific theory/lab hour splits, faculty custom "
            "preferred slots, and configured gap/consecutive-session limits are not stored "
            "in the current schema or ontology and are not inferred."
        ],
    }


def build_faculty_workload_report(context, teacher_id=None, hard_weight=0.8, soft_weight=0.2):
    rows, _ = _workload_rows(context)
    if teacher_id:
        rows = [row for row in rows if row["faculty_id"] == teacher_id]
        if not rows:
            raise ReportNotFoundError("Faculty member not found for the selected filters.")

    validation_context = {
        **context,
        "teachers": context.get("all_teachers", context["teachers"]),
    }
    validation_rows, _ = _workload_rows(validation_context)
    accuracy_report = build_timetable_accuracy_report(
        validation_context, validation_rows,
        hard_weight, soft_weight,
    )
    violation_by_teacher = defaultdict(list)
    for item in accuracy_report["violations"]:
        if item.get("faculty_id"):
            violation_by_teacher[item["faculty_id"]].append(item)
    for row in rows:
        row["violations"] = violation_by_teacher.get(row["faculty_id"], [])

    summary = {
        "faculty_count": len(rows),
        "underloaded": sum(row["workload_status"] == "Underloaded" for row in rows),
        "optimal": sum(row["workload_status"] in ("Normal Load", "Optimal") for row in rows),
        "normal_load": sum(row["workload_status"] in ("Normal Load", "Optimal") for row in rows),
        "overloaded": sum(row["workload_status"] == "Overloaded" for row in rows),
        "cannot_determine": sum(
            str(row["workload_status"]).startswith("Cannot determine") for row in rows
        ),
        "expected_hours": round(sum(
            row["expected_hours_per_week"] or 0
            for row in rows
            if row["expected_hours_per_week"] is not None
        ), 2),
        "actual_hours": round(sum(row["actual_hours_per_week"] for row in rows), 2),
        "workload_difference": round(sum(
            row["workload_difference"]
            for row in rows
            if row["workload_difference"] is not None
        ), 2) if any(row["workload_difference"] is not None for row in rows) else None,
    }
    return {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "filters": context["filters"],
        "timetable": accuracy_report["timetable"],
        "summary": summary,
        "faculty": rows,
        "workload_status_distribution": {
            status: summary[key]
            for status, key in (
                ("Underloaded", "underloaded"),
                ("Normal Load", "normal_load"),
                ("Overloaded", "overloaded"),
                ("Cannot determine", "cannot_determine"),
            )
            if summary[key] > 0 or status != "Cannot determine"
        },
    }


def get_faculty_workload_report(
    institution_id,
    department_id=None,
    semester_id=None,
    academic_year=None,
    timetable_id=None,
    teacher_id=None,
    hard_weight=0.8,
    soft_weight=0.2,
):
    context = _get_report_context(
        institution_id, department_id, semester_id, academic_year, timetable_id
    )
    return build_faculty_workload_report(
        context, teacher_id, hard_weight, soft_weight
    )


def get_timetable_accuracy_report(
    institution_id,
    department_id=None,
    semester_id=None,
    academic_year=None,
    timetable_id=None,
    hard_weight=0.8,
    soft_weight=0.2,
):
    context = _get_report_context(
        institution_id, department_id, semester_id, academic_year, timetable_id
    )
    validation_context = {
        **context,
        "teachers": context.get("all_teachers", context["teachers"]),
    }
    workloads, _ = _workload_rows(validation_context)
    return build_timetable_accuracy_report(
        validation_context, workloads, hard_weight, soft_weight
    )


def _format_worksheet(ws, title, report, headers, rows):
    header_fill = PatternFill(start_color="2563EB", end_color="2563EB", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    title_font = Font(name="Calibri", size=14, bold=True, color="1E3A8A")
    meta_font = Font(name="Calibri", size=9, italic=True, color="475569")
    border_side = Side(style="thin", color="CBD5E1")
    cell_border = Border(left=border_side, right=border_side, top=border_side, bottom=border_side)

    ws.views.sheetView[0].showGridLines = True
    ws.cell(row=1, column=1, value=title).font = title_font
    sub_title = (
        f"Department: {report.get('filters', {}).get('department_name') or 'All departments'} | "
        f"Semester: {report.get('timetable', {}).get('semester') or 'N/A'} | "
        f"Academic Year: {report.get('timetable', {}).get('academic_year') or 'N/A'}"
    )
    ws.cell(row=2, column=1, value=sub_title).font = meta_font
    ws.cell(row=3, column=1, value=f"Generated: {report.get('generated_at', '')}").font = meta_font

    # Headers at row 5
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=5, column=col_idx, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = cell_border

    # Data rows starting at row 6
    for row_idx, row_data in enumerate(rows, start=6):
        for col_idx, val in enumerate(row_data, start=1):
            display_val = val if (val is not None and val != "") else "-"
            cell = ws.cell(row=row_idx, column=col_idx, value=display_val)
            cell.font = Font(name="Calibri", size=10)
            cell.border = cell_border
            if isinstance(val, (int, float)):
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    # Column widths
    for col in ws.columns:
        col_letter = col[0].column_letter
        max_len = 0
        for cell in col:
            val_str = str(cell.value or "")
            if cell.row >= 5:
                max_len = max(max_len, len(val_str))
        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 50)


def generate_faculty_workload_excel(report):
    wb = openpyxl.Workbook()
    # Sheet 1: Overview
    ws_overview = wb.active
    ws_overview.title = "Overview"
    summary = report.get("summary", {})
    overview_headers = ["Metric", "Value"]
    overview_rows = [
        ["Faculty count", summary.get("faculty_count", 0)],
        ["Expected teaching hours/week", summary.get("expected_hours", "N/A")],
        ["Actual teaching hours/week", summary.get("actual_hours", 0)],
        ["Workload difference (Expected - Actual)", summary.get("workload_difference", "N/A")],
        ["Underloaded faculty", summary.get("underloaded", 0)],
        ["Optimal faculty", summary.get("optimal", 0)],
        ["Overloaded faculty", summary.get("overloaded", 0)],
    ]
    _format_worksheet(ws_overview, "Faculty Workload Overview", report, overview_headers, overview_rows)

    # Sheet 2: Faculty Workload
    ws_faculty = wb.create_sheet(title="Faculty Workload")
    faculty_headers = [
        "Faculty Name", "Designation", "Department", "Limit h/w",
        "Theory Hours", "Lab Hours", "Project / Other Hours", "Total Weekly Hours",
        "Theory sessions", "Lab sessions", "Project sessions", "Teaching periods",
        "Sections", "Subjects", "Working days", "Max sessions/day",
        "Availability Status", "Workload Status", "Workload Calculation"
    ]
    faculty_rows = []
    for f in report.get("faculty", []):
        faculty_rows.append([
            f.get("faculty_name"),
            f.get("designation") or "Not provided",
            f.get("department") or "Not provided",
            f.get("maximum_hours_per_week"),
            f.get("theory_hours"),
            f.get("lab_hours"),
            f.get("project_hours", 0),
            f.get("actual_hours_per_week"),
            f.get("theory_sessions"),
            f.get("lab_sessions"),
            f.get("project_sessions", 0),
            f.get("teaching_periods"),
            f.get("sections_handled"),
            f.get("subjects_handled"),
            f.get("working_days"),
            f.get("maximum_sessions_in_one_day"),
            f.get("availability_status"),
            f.get("workload_status"),
            f.get("workload_calculation"),
        ])
    _format_worksheet(ws_faculty, "Faculty Workload Comparison", report, faculty_headers, faculty_rows)

    # Sheet 3: Daily Timetable
    ws_tt = wb.create_sheet(title="Daily Timetable")
    tt_headers = ["Faculty", "Day", "Start", "End", "Subject Code", "Subject", "Section", "Room", "Type", "Batch"]
    tt_rows = []
    for f in report.get("faculty", []):
        for item in f.get("daily_timetable", []):
            tt_rows.append([
                f.get("faculty_name"),
                item.get("day"),
                item.get("start_time"),
                item.get("end_time"),
                item.get("subject_code"),
                item.get("subject"),
                item.get("section"),
                item.get("room"),
                "Lab" if item.get("is_lab") else "Theory",
                item.get("batch") or "",
            ])
    _format_worksheet(ws_tt, "Faculty Daily Timetables", report, tt_headers, tt_rows)

    # Sheet 4: Violations
    ws_violations = wb.create_sheet(title="Violations")
    v_headers = ["Violation ID", "Constraint", "Category", "Faculty", "Subject Code", "Subject", "Section", "Room", "Day", "Time", "Explanation", "Recommended Correction"]
    v_rows = []
    for f in report.get("faculty", []):
        for v in f.get("violations", []):
            v_rows.append([
                v.get("id"),
                v.get("constraint"),
                v.get("category"),
                f.get("faculty_name"),
                v.get("subject_code"),
                v.get("subject"),
                v.get("section"),
                v.get("room"),
                v.get("day"),
                v.get("time_slot"),
                v.get("explanation"),
                v.get("recommended_correction"),
            ])
    _format_worksheet(ws_violations, "Faculty Scheduling Violations", report, v_headers, v_rows)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def generate_timetable_accuracy_excel(report):
    wb = openpyxl.Workbook()
    # Sheet 1: Summary
    ws_summary = wb.active
    ws_summary.title = "Summary"
    summary = report.get("summary", {})
    summary_headers = ["Metric", "Value"]
    summary_rows = [
        ["Validation status", summary.get("validation_status", "INCOMPLETE")],
        ["Total scheduled sessions", summary.get("total_scheduled_sessions", 0)],
        ["Total theory sessions", summary.get("total_theory_sessions", 0)],
        ["Total lab sessions", summary.get("total_lab_sessions", 0)],
        ["Total teaching hours", summary.get("total_teaching_hours", 0)],
        ["Hard constraint checks total", summary.get("total_hard_checks", 0)],
        ["Hard constraint checks passed", summary.get("passed_hard_checks", 0)],
        ["Hard constraint checks failed", summary.get("failed_hard_checks", 0)],
        ["Hard constraint compliance (%)", summary.get("hard_compliance_pct", "N/A")],
        ["Soft constraint satisfaction (%)", summary.get("soft_satisfaction_pct", "N/A")],
        ["Overall timetable quality score (%)", summary.get("overall_quality_score", "N/A")],
        ["Score formula", summary.get("score_formula", "Not calculated")],
    ]
    _format_worksheet(ws_summary, "Timetable Quality Summary", report, summary_headers, summary_rows)

    # Sheet 2: Constraint Checks
    ws_checks = wb.create_sheet(title="Constraint Checks")
    check_headers = ["Constraint", "Category", "Total Checks", "Passed", "Failed", "Satisfaction (%)", "Status"]
    check_rows = []
    for c in report.get("constraint_checks", []):
        check_rows.append([
            c.get("constraint"),
            c.get("category"),
            c.get("total_checks"),
            c.get("passed"),
            c.get("failed"),
            c.get("satisfaction_pct"),
            c.get("status"),
        ])
    _format_worksheet(ws_checks, "Constraint-wise Validation Checks", report, check_headers, check_rows)

    # Sheet 3: Violations
    ws_violations = wb.create_sheet(title="Violations")
    v_headers = ["Violation ID", "Constraint", "Category", "Faculty", "Subject Code", "Subject", "Section", "Room", "Day", "Time", "Explanation", "Recommended Correction"]
    v_rows = []
    for v in report.get("violations", []):
        v_rows.append([
            v.get("id"),
            v.get("constraint"),
            v.get("category"),
            v.get("faculty"),
            v.get("subject_code"),
            v.get("subject"),
            v.get("section"),
            v.get("room"),
            v.get("day"),
            v.get("time_slot"),
            v.get("explanation"),
            v.get("recommended_correction"),
        ])
    _format_worksheet(ws_violations, "Timetable Validation Violations", report, v_headers, v_rows)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output
