import math
import random
from timetable.requirements import project_daily_theory_limit
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, time as datetime_time
from typing import Dict, List, Optional, Set, Tuple

from constants import BREAK_TIMES, WEEKDAYS
from models.db_models import ClassSession, Room, Section, Teacher, TimeSlot


def _filter_atomic_slots(time_slots: List[TimeSlot]) -> List[TimeSlot]:
    """Filter active time slots to deduplicated atomic teaching periods (excluding breaks & composite lab slots)."""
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
        for brk in BREAK_TIMES.values():
            if ts.start_time < brk['end'] and ts.end_time > brk['start']:
                return True
        return False

    non_break = [ts for ts in time_slots if getattr(ts, 'is_active', True) and not _is_break(ts)]
    base_slots = [ts for ts in non_break if _duration_mins(ts) <= 75]
    candidates = base_slots if base_slots else non_break
    candidates.sort(key=lambda ts: (ts.start_time or datetime_time(0, 0), ts.slot_order or 0))

    atomic: List[TimeSlot] = []
    for ts in candidates:
        if not atomic:
            atomic.append(ts)
            continue
        if ts.start_time >= atomic[-1].end_time:
            atomic.append(ts)
    return atomic


class Chromosome:
    """Represents a complete timetable solution for GA optimization."""

    DAYS_OF_WEEK = list(WEEKDAYS)

    def __init__(
        self,
        class_sessions: List[ClassSession],
        time_slots: List[TimeSlot],
        rooms: List[Room],
        teachers: List[Teacher],
        subjects: Optional[List] = None,
        sections: Optional[List[Section]] = None,
        teacher_candidates_map: Optional[Dict[str, List[str]]] = None,
        section_home_rooms: Optional[Dict[str, str]] = None,
    ):
        self.all_time_slots = list(time_slots or [])
        self.time_slots = _filter_atomic_slots(self.all_time_slots) or sorted(
            self.all_time_slots, key=lambda s: (s.start_time or datetime_time(0, 0), s.slot_order or 0)
        )
        self.rooms = list(rooms or [])
        self.teachers = list(teachers or [])
        self.subjects = list(subjects or [])
        self.sections = list(sections or [])
        self.teacher_candidates_map = teacher_candidates_map or {}
        self.section_home_rooms = dict(section_home_rooms or {})

        self.slot_by_id: Dict[str, TimeSlot] = {s.id: s for s in self.time_slots}
        self.slot_index_by_id: Dict[str, int] = {s.id: i for i, s in enumerate(self.time_slots)}
        self.subjects_by_id: Dict[str, object] = {s.id: s for s in self.subjects}
        self.rooms_by_id: Dict[str, Room] = {r.id: r for r in self.rooms}
        self.teachers_by_id: Dict[str, Teacher] = {t.id: t for t in self.teachers}
        self.sections_by_id: Dict[str, Section] = {sec.id: sec for sec in self.sections}
        self.valid_lab_block_starts: List[str] = self._compute_valid_lab_starts()

        self.genes = self._copy_class_sessions(class_sessions)
        self.fitness_score: Optional[float] = None
        self.constraints_violated: int = 0
        self.validation_summary: Dict = {}

    def _compute_valid_lab_starts(self) -> List[str]:
        """Return start slot IDs for contiguous 2-period non-break blocks (e.g. 09-11, 11:20-13:20, 14-16)."""
        starts: List[str] = []
        idx = 0
        while idx < len(self.time_slots) - 1:
            s1 = self.time_slots[idx]
            s2 = self.time_slots[idx + 1]
            if s1.end_time == s2.start_time and not self._is_break_slot(s1) and not self._is_break_slot(s2):
                starts.append(s1.id)
                idx += 2
            else:
                idx += 1
        return starts

    @staticmethod
    def _is_break_slot(slot: TimeSlot) -> bool:
        if not slot or not slot.start_time or not slot.end_time:
            return False
        for brk in BREAK_TIMES.values():
            if slot.start_time < brk['end'] and slot.end_time > brk['start']:
                return True
        return False

    @staticmethod
    def _norm_room_number(room: Optional[Room]) -> str:
        return (room.room_number or '').strip().upper() if room else ''

    def _copy_class_sessions(self, classes: List[ClassSession]) -> List[Dict]:
        """Convert ClassSession objects to mutable gene dictionaries."""
        genes = []
        for cls in classes:
            duration = max(1, int(getattr(cls, 'duration_slots', 1) or 1))
            batch = (getattr(cls, 'batch', None) or '').strip().upper()
            is_lab = duration >= 2 or bool(batch)
            genes.append({
                'id': cls.id,
                'subject_id': cls.subject_id,
                'teacher_id': cls.teacher_id,
                'secondary_teacher_id': getattr(cls, 'secondary_teacher_id', None),
                'section_id': cls.section_id,
                'room_id': cls.room_id,
                'time_slot_id': cls.time_slot_id,
                'day_of_week': getattr(cls, 'day_of_week', None),
                'is_scheduled': bool(getattr(cls, 'is_scheduled', False)),
                'duration_slots': duration,
                'batch': batch,
                'is_lab': is_lab,
                'teacher_candidates': list(self.teacher_candidates_map.get(cls.id, [])),
            })
        return genes

    @classmethod
    def from_plan(
        cls,
        plan: List[Dict],
        class_sessions: List[ClassSession],
        time_slots: List[TimeSlot],
        rooms: List[Room],
        teachers: List[Teacher],
        subjects: Optional[List] = None,
        sections: Optional[List[Section]] = None,
        teacher_candidates_map: Optional[Dict[str, List[str]]] = None,
        section_home_rooms: Optional[Dict[str, str]] = None,
    ) -> 'Chromosome':
        """Construct a Chromosome populated from an existing placement plan."""
        chrom = cls(
            class_sessions=class_sessions,
            time_slots=time_slots,
            rooms=rooms,
            teachers=teachers,
            subjects=subjects,
            sections=sections,
            teacher_candidates_map=teacher_candidates_map,
            section_home_rooms=section_home_rooms,
        )
        by_id = {p['class_session_id']: p for p in (plan or [])}
        for gene in chrom.genes:
            p = by_id.get(gene['id'])
            if p:
                gene['day_of_week'] = p.get('day')
                gene['time_slot_id'] = p.get('time_slot_id')
                gene['room_id'] = p.get('room_id')
                gene['teacher_id'] = p.get('teacher_id')
                gene['secondary_teacher_id'] = p.get('secondary_teacher_id')
                gene['batch'] = (p.get('batch') or gene.get('batch') or '').strip().upper()
                gene['is_lab'] = bool(p.get('is_lab', gene.get('is_lab', False)))
                gene['is_scheduled'] = bool(gene['day_of_week'] and gene['time_slot_id'] and gene['room_id'])
            else:
                gene['is_scheduled'] = False
        return chrom

    def to_plan(self) -> List[Dict]:
        """Convert scheduled genes back into placement dictionaries."""
        plan: List[Dict] = []
        for gene in self.genes:
            if not gene.get('is_scheduled'):
                continue
            plan.append({
                'class_session_id': gene['id'],
                'section_id': gene['section_id'],
                'day': gene['day_of_week'],
                'time_slot_id': gene['time_slot_id'],
                'room_id': gene['room_id'],
                'teacher_id': gene['teacher_id'],
                'secondary_teacher_id': gene.get('secondary_teacher_id'),
                'batch': gene.get('batch', ''),
                'subject_hours': gene.get('duration_slots', 1),
                'is_lab': bool(gene.get('is_lab', False)),
            })
        return plan

    def _get_session_slots(self, start_slot_id: Optional[str], duration: int) -> List[str]:
        """Return contiguous non-break atomic slot IDs occupied by a session."""
        if not start_slot_id or start_slot_id not in self.slot_index_by_id:
            return []
        idx = self.slot_index_by_id[start_slot_id]
        count = max(1, int(duration or 1))
        if idx + count > len(self.time_slots):
            return []
        block = self.time_slots[idx: idx + count]
        for s in block:
            if self._is_break_slot(s):
                return []
        for left, right in zip(block, block[1:]):
            if left.end_time != right.start_time:
                return []
        return [s.id for s in block]

    def _find_consecutive_slots(self, sorted_slots: List[TimeSlot], duration: int) -> List[List[TimeSlot]]:
        """Find all contiguous non-break slot blocks of the given duration."""
        if len(sorted_slots) < duration:
            return []
        blocks: List[List[TimeSlot]] = []
        for i in range(len(sorted_slots) - duration + 1):
            candidate = sorted_slots[i: i + duration]
            if any(self._is_break_slot(s) for s in candidate):
                continue
            if all(left.end_time == right.start_time for left, right in zip(candidate, candidate[1:])):
                blocks.append(candidate)
        return blocks

    def _teacher_is_available(self, teacher: Teacher, day: str, slot: TimeSlot) -> bool:
        """Return False when teacher is on leave or unavailable for the given day and slot."""
        if not teacher or getattr(teacher, 'is_on_leave', False):
            return False
        for unavailable in (getattr(teacher, 'unavailable_slots', None) or []):
            if (unavailable.day_of_week or '').lower() != (day or '').lower():
                continue
            if self._times_overlap(unavailable.start_time, unavailable.end_time, slot.start_time, slot.end_time):
                return False
        return True

    @staticmethod
    def _room_is_available(room: Room, day: str) -> bool:
        records = getattr(room, 'available_slots', None) or []
        if not records:
            return True
        day_records = [r for r in records if (r.day_of_week or '').lower() == (day or '').lower()]
        return not day_records or any(bool(r.is_available) for r in day_records)

    @staticmethod
    def _times_overlap(start1, end1, start2, end2) -> bool:
        return start1 < end2 and start2 < end1

    def _get_gene_teachers(self, gene: Dict) -> List[Teacher]:
        teachers: List[Teacher] = []
        for tid in (gene.get('teacher_id'), gene.get('secondary_teacher_id')):
            if not tid:
                continue
            t = self.teachers_by_id.get(tid)
            if t and t not in teachers:
                teachers.append(t)
        return teachers

    def _eligible_teacher_ids_for_gene(self, gene: Dict) -> List[str]:
        subject = self.subjects_by_id.get(gene['subject_id'])
        subj_teacher_ids = [t.id for t in (getattr(subject, 'teachers', None) or [])] if subject else []
        subj_set = set(subj_teacher_ids)
        cands = [tid for tid in (gene.get('teacher_candidates') or []) if not subj_set or tid in subj_set]
        if cands:
            return cands
        if subj_teacher_ids:
            return subj_teacher_ids
        return [gene['teacher_id']] if gene.get('teacher_id') else []

    def initialize_random(self):
        """Initialize with constraint-aware randomized assignments respecting RVITM rules."""
        for gene in self.genes:
            gene['day_of_week'] = None
            gene['time_slot_id'] = None
            gene['room_id'] = None
            gene['is_scheduled'] = False
            if not gene.get('is_lab'):
                gene['secondary_teacher_id'] = None

        lab_indices = [i for i, g in enumerate(self.genes) if g.get('is_lab')]
        theory_indices = [i for i, g in enumerate(self.genes) if not g.get('is_lab')]
        random.shuffle(lab_indices)
        random.shuffle(theory_indices)

        lab_rooms = [r for r in self.rooms if (r.room_type or '').lower() == 'lab']
        lecture_rooms = [r for r in self.rooms if (r.room_type or '').lower() != 'lab']

        theory_teacher_lock: Dict[Tuple[str, str], str] = {}

        for gene_index in lab_indices:
            gene = self.genes[gene_index]
            cands = self._eligible_teacher_ids_for_gene(gene)
            if gene.get('teacher_id') and gene['teacher_id'] in cands:
                ordered_teachers = [gene['teacher_id']] + [t for t in cands if t != gene['teacher_id']]
            else:
                ordered_teachers = list(cands)

            days = list(self.DAYS_OF_WEEK)
            random.shuffle(days)
            blocks = list(self.valid_lab_block_starts)
            random.shuffle(blocks)
            rooms = list(lab_rooms)
            random.shuffle(rooms)

            placed = False
            for day in days:
                if placed:
                    break
                for start_id in blocks:
                    if placed:
                        break
                    for tid in ordered_teachers:
                        gene['teacher_id'] = tid
                        gene['secondary_teacher_id'] = None
                        for room in rooms:
                            if self.is_valid_assignment(gene_index, day, start_id, room.id):
                                gene['day_of_week'] = day
                                gene['time_slot_id'] = start_id
                                gene['room_id'] = room.id
                                gene['is_scheduled'] = True
                                placed = True
                                break
                        if placed:
                            break

        for gene_index in theory_indices:
            gene = self.genes[gene_index]
            lock_key = (gene['section_id'], gene['subject_id'])
            if lock_key in theory_teacher_lock:
                ordered_teachers = [theory_teacher_lock[lock_key]]
            else:
                ordered_teachers = list(self._eligible_teacher_ids_for_gene(gene))

            home_room_id = self.section_home_rooms.get(gene['section_id'])
            rooms = sorted(
                lecture_rooms,
                key=lambda r: (0 if r.id == home_room_id else 1, random.random()),
            )
            days = list(self.DAYS_OF_WEEK)
            random.shuffle(days)
            slots = list(self.time_slots)
            random.shuffle(slots)

            placed = False
            for tid in ordered_teachers:
                if placed:
                    break
                gene['teacher_id'] = tid
                for day in days:
                    if placed:
                        break
                    for slot in slots:
                        if placed:
                            break
                        for room in rooms:
                            if self.is_valid_assignment(gene_index, day, slot.id, room.id):
                                gene['day_of_week'] = day
                                gene['time_slot_id'] = slot.id
                                gene['room_id'] = room.id
                                gene['is_scheduled'] = True
                                theory_teacher_lock[lock_key] = tid
                                placed = True
                                break

        return self

    def copy(self) -> 'Chromosome':
        new_chromosome = Chromosome(
            [],
            self.all_time_slots,
            self.rooms,
            self.teachers,
            self.subjects,
            self.sections,
            self.teacher_candidates_map,
            self.section_home_rooms,
        )
        new_chromosome.genes = deepcopy(self.genes)
        new_chromosome.fitness_score = self.fitness_score
        new_chromosome.constraints_violated = self.constraints_violated
        new_chromosome.validation_summary = deepcopy(self.validation_summary)
        return new_chromosome

    def get_schedule_grid(self) -> Dict:
        grid = {}
        for gene in self.genes:
            if gene['is_scheduled']:
                key = (gene['day_of_week'], gene['time_slot_id'])
                grid.setdefault(key, []).append(gene)
        return grid

    def is_valid_assignment(self, gene_index: int, day: str, slot_id: str, room_id: str) -> bool:
        """Check whether assigning (day, slot_id, room_id) to gene_index satisfies ALL hard constraints."""
        if day not in self.DAYS_OF_WEEK:
            return False

        gene = self.genes[gene_index]
        duration_slots = max(1, int(gene.get('duration_slots', 1) or 1))
        session_slots = self._get_session_slots(slot_id, duration_slots)
        if len(session_slots) != duration_slots:
            return False
        session_slot_set = set(session_slots)

        subject = self.subjects_by_id.get(gene['subject_id'])
        room = self.rooms_by_id.get(room_id)
        section = self.sections_by_id.get(gene['section_id'])
        is_lab = bool(gene.get('is_lab')) or duration_slots >= 2
        gene_batch = (gene.get('batch') or '').strip().upper()

        if not room:
            return False
        room_type = (room.room_type or '').lower()
        if is_lab and room_type != 'lab':
            return False
        if not is_lab and room_type == 'lab':
            return False
        if not self._room_is_available(room, day):
            return False

        if section:
            req_cap = section.student_count or 0
            if is_lab and gene_batch:
                batch_count = len(getattr(section, 'student_batches', None) or []) or 3
                req_cap = math.ceil(req_cap / max(1, batch_count))
            if (room.capacity or 0) < req_cap:
                return False

        gene_teachers = self._get_gene_teachers(gene)
        if not gene_teachers:
            return False
        for teacher in gene_teachers:
            if subject and getattr(subject, 'teachers', None):
                if not any(s.id == subject.id for s in (teacher.subjects or [])):
                    return False
            for sid in session_slots:
                slot = self.slot_by_id.get(sid)
                if not slot or not self._teacher_is_available(teacher, day, slot):
                    return False

        gene_teacher_ids = {t.id for t in gene_teachers}
        teacher_day_hours = {t.id: duration_slots for t in gene_teachers}
        teacher_week_hours = {t.id: duration_slots for t in gene_teachers}
        room_num = self._norm_room_number(room)
        same_subject_day_hours = 0 if is_lab else 1

        for idx, other_gene in enumerate(self.genes):
            if idx == gene_index or not other_gene.get('is_scheduled'):
                continue

            other_dur = max(1, int(other_gene.get('duration_slots', 1) or 1))
            other_teacher_ids = {other_gene.get('teacher_id'), other_gene.get('secondary_teacher_id')} - {None}

            for tid in other_teacher_ids & gene_teacher_ids:
                teacher_week_hours[tid] += other_dur
                if other_gene.get('day_of_week') == day:
                    teacher_day_hours[tid] += other_dur

            if other_gene.get('day_of_week') != day:
                continue

            if not is_lab and not other_gene.get('is_lab'):
                if (
                    other_gene['section_id'] == gene['section_id']
                    and other_gene['subject_id'] == gene['subject_id']
                ):
                    same_subject_day_hours += other_dur

            other_slots = self._get_session_slots(other_gene.get('time_slot_id'), other_dur)
            if not other_slots or not any(sid in session_slot_set for sid in other_slots):
                continue

            if other_teacher_ids & gene_teacher_ids:
                return False

            other_room = self.rooms_by_id.get(other_gene.get('room_id'))
            if other_gene.get('room_id') == room_id or (room_num and self._norm_room_number(other_room) == room_num):
                return False

            if other_gene['section_id'] == gene['section_id']:
                other_batch = (other_gene.get('batch') or '').strip().upper()
                if not gene_batch or not other_batch or gene_batch == other_batch:
                    return False

        if not is_lab and same_subject_day_hours > project_daily_theory_limit(subject):
            return False

        for teacher in gene_teachers:
            if teacher.max_hours_per_day and teacher_day_hours[teacher.id] > teacher.max_hours_per_day:
                return False
            if teacher.max_hours_per_week and teacher_week_hours[teacher.id] > teacher.max_hours_per_week:
                return False

        return True

    def __repr__(self):
        return f"Chromosome(fitness={self.fitness_score}, violations={self.constraints_violated})"
