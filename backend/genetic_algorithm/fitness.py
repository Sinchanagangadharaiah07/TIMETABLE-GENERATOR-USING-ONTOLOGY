import math
from collections import defaultdict
from typing import Dict, List, Tuple

from constants import BREAK_TIMES, WEEKDAYS
from ontology.engine import OntologyEngine
from timetable.requirements import project_daily_theory_limit
from .chromosome import Chromosome


class FitnessEvaluator:
    """Evaluates timetable chromosome validity and scheduling quality using ontology & RVITM constraints."""

    def __init__(self, ontology_engine: OntologyEngine):
        self.ontology_engine = ontology_engine

    def evaluate(self, chromosome: Chromosome) -> float:
        """Return fitness score in [0.0, 100.0]. Invalid solutions never score 100.0."""
        result = self.evaluate_detailed(chromosome)
        return result['fitness_score']

    def evaluate_detailed(self, chromosome: Chromosome) -> Dict:
        """Reject hard-invalid chromosomes before considering soft schedule quality."""
        hard_violations, hard_details = self._count_hard_violations(chromosome)
        chromosome.constraints_violated = hard_violations
        if hard_violations > 0:
            soft_penalty = 0.0
            soft_details = {'skipped': 'Hard constraints failed'}
            optimization_bonus = 0.0
            score = 0.0
        else:
            soft_penalty, soft_details = self._calculate_soft_penalties(chromosome)
            optimization_bonus = self._calculate_optimization_bonus(chromosome)
            score = round(max(0.0, min(100.0, 100.0 - soft_penalty + optimization_bonus)), 2)

        chromosome.fitness_score = score
        chromosome.validation_summary = {
            'valid': hard_violations == 0,
            'fitness_score': score,
            'hard_violations': hard_violations,
            'soft_penalty': round(soft_penalty, 2),
            'optimization_bonus': round(optimization_bonus, 2),
            'hard_details': hard_details,
            'soft_details': soft_details,
        }
        return chromosome.validation_summary

    def _count_hard_violations(self, chromosome: Chromosome) -> Tuple[int, List[str]]:
        """Check all hard constraints including coverage, credits, clashes, labs, breaks, and 5-day spread."""
        violations = 0
        details: List[str] = []

        if not chromosome.genes:
            return 1, ['No sessions to schedule']

        check_teacher = self.ontology_engine.has_hard_constraint('NoTeacherConflict')
        check_room = self.ontology_engine.has_hard_constraint('NoRoomConflict')
        check_section = self.ontology_engine.has_hard_constraint('NoSectionConflict')
        check_capacity = self.ontology_engine.has_hard_constraint('RoomCapacityConstraint')
        check_room_type = self.ontology_engine.has_hard_constraint('RoomTypeConstraint')
        check_avail = self.ontology_engine.has_hard_constraint('TeacherAvailabilityConstraint')

        teacher_slots = set()
        room_slots = set()
        room_num_slots = set()
        full_section_slots = set()
        batch_slots = set()

        teacher_day_load = defaultdict(int)
        teacher_week_load = defaultdict(int)
        theory_teachers_by_sec_subj = defaultdict(set)
        theory_day_subject_hours = defaultdict(int)
        section_days = defaultdict(set)

        expected_hours = defaultdict(int)
        scheduled_hours = defaultdict(int)

        for gene in chromosome.genes:
            dur = max(1, int(gene.get('duration_slots', 1) or 1))
            expected_hours[(gene['section_id'], gene['subject_id'])] += dur

            if not gene.get('is_scheduled'):
                violations += 1
                details.append(f"Unscheduled session {gene['id']}")
                continue

            day = gene.get('day_of_week')
            if day not in WEEKDAYS:
                violations += 1
                details.append(f"Invalid working day '{day}' for session {gene['id']}")
                continue

            section_days[gene['section_id']].add(day)
            scheduled_hours[(gene['section_id'], gene['subject_id'])] += dur

            session_slots = chromosome._get_session_slots(gene.get('time_slot_id'), dur)
            if len(session_slots) != dur:
                violations += 2
                details.append(f"Session {gene['id']} has non-contiguous or break-overlapping slots")
                session_slots = [gene.get('time_slot_id')] if gene.get('time_slot_id') else []

            for sid in session_slots:
                slot = chromosome.slot_by_id.get(sid)
                if slot and any(
                    slot.start_time < brk['end'] and slot.end_time > brk['start']
                    for brk in BREAK_TIMES.values()
                ):
                    violations += 1
                    details.append(f"Break violation for session {gene['id']}")

            subject = chromosome.subjects_by_id.get(gene['subject_id'])
            section = chromosome.sections_by_id.get(gene['section_id'])
            room = chromosome.rooms_by_id.get(gene.get('room_id'))
            is_lab = bool(gene.get('is_lab')) or dur >= 2
            batch = (gene.get('batch') or '').strip().upper()

            if is_lab:
                if dur != 2:
                    violations += 2
                    details.append(f"Lab session {gene['id']} duration is {dur}, expected 2")
                if not batch:
                    violations += 1
                    details.append(f"Lab session {gene['id']} missing batch code")
            else:
                if gene.get('teacher_id'):
                    theory_teachers_by_sec_subj[(gene['section_id'], gene['subject_id'])].add(gene['teacher_id'])
                theory_day_subject_hours[(gene['section_id'], gene['subject_id'], day)] += dur

            # Room checks
            if not room:
                violations += 1
                details.append(f"Missing room for session {gene['id']}")
            else:
                if check_room_type:
                    room_type = (room.room_type or '').lower()
                    if is_lab and room_type != 'lab':
                        violations += 1
                        details.append(f"Lab session {gene['id']} assigned non-lab room {room.room_number}")
                    elif not is_lab and room_type == 'lab':
                        violations += 1
                        details.append(f"Theory session {gene['id']} assigned lab room {room.room_number}")

                if check_capacity and section:
                    req_cap = section.student_count or 0
                    if is_lab and batch:
                        batch_count = len(getattr(section, 'student_batches', None) or []) or 3
                        req_cap = math.ceil(req_cap / max(1, batch_count))
                    if (room.capacity or 0) < req_cap:
                        violations += 1
                        details.append(f"Room {room.room_number} capacity below {req_cap}")

                if not chromosome._room_is_available(room, day):
                    violations += 1
                    details.append(f"Room {room.room_number} unavailable on {day}")

                room_num = chromosome._norm_room_number(room)
                for sid in session_slots:
                    if check_room:
                        r_key = (room.id, day, sid)
                        rn_key = (room_num, day, sid) if room_num else None
                        if r_key in room_slots or (rn_key and rn_key in room_num_slots):
                            violations += 1
                            details.append(f"Room clash on {day} in {room.room_number}")
                        room_slots.add(r_key)
                        if rn_key:
                            room_num_slots.add(rn_key)

            # Section / batch checks
            if check_section:
                for sid in session_slots:
                    if not batch:
                        if (gene['section_id'], day, sid) in full_section_slots or (gene['section_id'], day, sid) in batch_slots_any(batch_slots):
                            pass
                        # Track via explicit full/any-batch sets below

            # Teacher checks
            teacher_ids = []
            for tid in (gene.get('teacher_id'), gene.get('secondary_teacher_id')):
                if tid and tid not in teacher_ids:
                    teacher_ids.append(tid)
            if not gene.get('teacher_id'):
                violations += 1
                details.append(f"Missing primary teacher for session {gene['id']}")

            for tid in teacher_ids:
                teacher = chromosome.teachers_by_id.get(tid)
                if not teacher:
                    violations += 1
                    details.append(f"Unknown teacher {tid}")
                    continue
                if subject and getattr(subject, 'teachers', None):
                    if not any(s.id == subject.id for s in (teacher.subjects or [])):
                        violations += 1
                        details.append(f"Teacher {teacher.employee_id} not eligible for {subject.code}")
                if check_avail:
                    if getattr(teacher, 'is_on_leave', False):
                        violations += 1
                        details.append(f"Teacher {teacher.employee_id} is on leave")
                    for sid in session_slots:
                        slot = chromosome.slot_by_id.get(sid)
                        if slot and not chromosome._teacher_is_available(teacher, day, slot):
                            violations += 1
                            details.append(f"Teacher {teacher.employee_id} unavailable on {day}")

                teacher_day_load[(tid, day)] += len(session_slots)
                teacher_week_load[tid] += len(session_slots)
                if check_teacher:
                    for sid in session_slots:
                        t_key = (tid, day, sid)
                        if t_key in teacher_slots:
                            violations += 1
                            details.append(f"Faculty clash for teacher {teacher.employee_id} on {day}")
                        teacher_slots.add(t_key)

        # Clean batch/section clash check across all scheduled genes
        if check_section:
            full_sec = set()
            any_batch_sec = set()
            exact_batch_sec = set()
            for gene in chromosome.genes:
                if not gene.get('is_scheduled'):
                    continue
                day = gene.get('day_of_week')
                dur = max(1, int(gene.get('duration_slots', 1) or 1))
                batch = (gene.get('batch') or '').strip().upper()
                slots = chromosome._get_session_slots(gene.get('time_slot_id'), dur)
                for sid in slots:
                    if not batch:
                        if (gene['section_id'], day, sid) in full_sec or (gene['section_id'], day, sid) in any_batch_sec:
                            violations += 1
                            details.append(f"Section conflict on {day}")
                        full_sec.add((gene['section_id'], day, sid))
                    else:
                        if (gene['section_id'], day, sid) in full_sec or (gene['section_id'], batch, day, sid) in exact_batch_sec:
                            violations += 1
                            details.append(f"Batch {batch} conflict on {day}")
                        exact_batch_sec.add((gene['section_id'], batch, day, sid))
                        any_batch_sec.add((gene['section_id'], day, sid))

        # Subject credit/hours completeness check
        for (sec_id, subj_id), req_h in expected_hours.items():
            act_h = scheduled_hours.get((sec_id, subj_id), 0)
            if act_h != req_h:
                violations += 1
                details.append(f"Hours mismatch for ({sec_id}, {subj_id}): {act_h} != {req_h}")

        # Consistent theory teacher check
        for key, tids in theory_teachers_by_sec_subj.items():
            if len(tids) > 1:
                violations += 1
                details.append(f"Inconsistent theory teachers for {key}")

        # Projects are theory sessions too, with their configured project
        # hours distributed across the week. Apply the same project-specific
        # daily allowance here as the backtracking and chromosome operators.
        for (sec_id, subj_id, day), hrs in theory_day_subject_hours.items():
            subject = chromosome.subjects_by_id.get(subj_id)
            daily_limit = max(2, project_daily_theory_limit(subject))
            if hrs > daily_limit:
                violations += 1
                details.append(
                    f"Subject {subj_id} has {hrs}h on {day} in section {sec_id} (max {daily_limit})"
                )

        # Teacher workload limits
        for (tid, day), total_slots in teacher_day_load.items():
            teacher = chromosome.teachers_by_id.get(tid)
            if teacher and teacher.max_hours_per_day and total_slots > teacher.max_hours_per_day:
                violations += 1
                details.append(f"Teacher {teacher.employee_id} exceeds daily cap on {day}")

        for tid, total_slots in teacher_week_load.items():
            teacher = chromosome.teachers_by_id.get(tid)
            if teacher and teacher.max_hours_per_week and total_slots > teacher.max_hours_per_week:
                violations += 1
                details.append(f"Teacher {teacher.employee_id} exceeds weekly cap")

        # All 5 working days covered for every section
        all_section_ids = {g['section_id'] for g in chromosome.genes}
        for sec_id in all_section_ids:
            missing_days = [d for d in WEEKDAYS if d not in section_days.get(sec_id, set())]
            if missing_days:
                violations += len(missing_days)
                details.append(f"Section {sec_id} missing working days: {', '.join(missing_days)}")

        return violations, details

    def _calculate_soft_penalties(self, chromosome: Chromosome) -> Tuple[float, Dict]:
        """Calculate soft penalties for daily imbalance, gaps, consecutive-day repetition, late slots, and ontology soft rules."""
        penalty = 0.0
        breakdown = {
            'daily_imbalance': 0.0,
            'consecutive_days': 0.0,
            'same_day_repeat': 0.0,
            'gaps': 0.0,
            'late_slots': 0.0,
            'teacher_preferences': 0.0,
            'workload_balance': 0.0,
            'lab_room_skew': 0.0,
        }

        section_day_theory_hours = defaultdict(int)
        section_day_has_lab = defaultdict(set)
        section_day_slots = defaultdict(set)
        section_subj_days = defaultdict(list)
        theory_day_subj_count = defaultdict(int)
        teacher_hours = defaultdict(int)
        lab_room_counts = defaultdict(int)

        for gene in chromosome.genes:
            if not gene.get('is_scheduled'):
                continue
            day = gene['day_of_week']
            dur = max(1, int(gene.get('duration_slots', 1) or 1))
            is_lab = bool(gene.get('is_lab')) or dur >= 2
            sec_id = gene['section_id']
            subj_id = gene['subject_id']

            slots = chromosome._get_session_slots(gene.get('time_slot_id'), dur)
            for sid in slots:
                idx = chromosome.slot_index_by_id.get(sid)
                if idx is not None:
                    section_day_slots[(sec_id, day)].add(idx)

            if is_lab:
                section_day_has_lab[(sec_id, day)].add(gene.get('time_slot_id'))
                if gene.get('room_id'):
                    lab_room_counts[gene['room_id']] += 1
            else:
                section_day_theory_hours[(sec_id, day)] += dur
                theory_day_subj_count[(sec_id, subj_id, day)] += 1
                section_subj_days[(sec_id, subj_id)].append(day)

            start_slot = chromosome.slot_by_id.get(gene.get('time_slot_id'))
            if start_slot and start_slot.start_time and start_slot.start_time.hour >= 16:
                breakdown['late_slots'] += 0.6

            for tid in (gene.get('teacher_id'), gene.get('secondary_teacher_id')):
                if not tid:
                    continue
                teacher_hours[tid] += dur
                teacher = chromosome.teachers_by_id.get(tid)
                if teacher and start_slot and self.ontology_engine.has_soft_constraint('PreferenceConstraint'):
                    breakdown['teacher_preferences'] += self.ontology_engine.check_teacher_preferences(teacher, start_slot) * 0.1

        # 1. Daily load balance across Mon-Fri per section
        all_section_ids = {g['section_id'] for g in chromosome.genes}
        for sec_id in all_section_ids:
            daily_loads = []
            for day in WEEKDAYS:
                load = section_day_theory_hours[(sec_id, day)] + 2 * len(section_day_has_lab[(sec_id, day)])
                daily_loads.append(load)
            if daily_loads:
                avg = sum(daily_loads) / len(daily_loads)
                imbalance = sum((x - avg) ** 2 for x in daily_loads) * 0.25
                low_days = sum(1 for x in daily_loads if x < 3) * 1.5
                breakdown['daily_imbalance'] += imbalance + low_days

        # Penalize repeated same-day theory periods only above the allowed
        # daily limit. A project can legitimately use multiple hours per day.
        for (sec_id, subj_id, _day), count in theory_day_subj_count.items():
            subject = chromosome.subjects_by_id.get(subj_id)
            daily_limit = max(2, project_daily_theory_limit(subject))
            if count > daily_limit:
                breakdown['same_day_repeat'] += (count - daily_limit) * 5.0

        # 3. Unnecessary consecutive-day repetition
        day_index = {d: i for i, d in enumerate(WEEKDAYS)}
        for (sec_id, subj_id), days in section_subj_days.items():
            unique_days = sorted({d for d in days if d in day_index}, key=day_index.get)
            adj_pairs = sum(
                1 for d1, d2 in zip(unique_days, unique_days[1:])
                if day_index[d2] == day_index[d1] + 1
            )
            weekly_periods = len(days)
            # For 2 or 3 periods/week across 5 days, 0 adjacent pairs is achievable.
            # For 4 periods/week across 5 days, minimum possible adjacent pairs is 2 (e.g. Mon,Tue,Thu,Fri).
            allowed_adj = max(0, weekly_periods - 2) if weekly_periods >= 4 else 0
            if weekly_periods == 4:
                allowed_adj = 2
            excess_adj = max(0, adj_pairs - allowed_adj)
            breakdown['consecutive_days'] += excess_adj * 1.5

        # 4. Internal daily gaps per section (skipping natural break transitions)
        for (sec_id, day), idx_set in section_day_slots.items():
            if len(idx_set) <= 1:
                continue
            lo, hi = min(idx_set), max(idx_set)
            gaps = (hi - lo + 1) - len(idx_set)
            if gaps > 0:
                breakdown['gaps'] += gaps * 0.75

        # 5. Ontology balanced workload soft constraint
        if self.ontology_engine.has_soft_constraint('BalancedWorkloadConstraint'):
            for tid, hrs in teacher_hours.items():
                teacher = chromosome.teachers_by_id.get(tid)
                if teacher and teacher.max_hours_per_week:
                    breakdown['workload_balance'] += self.ontology_engine.check_balanced_workload(teacher, hrs) * 0.5

        # 6. Lab room skew
        lab_rooms_total = [r for r in chromosome.rooms if (r.room_type or '').lower() == 'lab']
        if len(lab_rooms_total) > 1 and lab_room_counts:
            counts = [lab_room_counts.get(r.id, 0) for r in lab_rooms_total]
            skew = max(counts) - min(counts)
            if skew > 3:
                breakdown['lab_room_skew'] += (skew - 3) * 0.25

        penalty = sum(breakdown.values())
        return penalty, breakdown

    def _calculate_optimization_bonus(self, chromosome: Chromosome) -> float:
        """Small positive bonus for qualified co-teaching & multi-subject parallel batch diversity."""
        bonus = 0.0
        lab_block_subjects = defaultdict(set)
        co_taught = 0
        total_labs = 0
        for gene in chromosome.genes:
            if not gene.get('is_scheduled'):
                continue
            if gene.get('is_lab') or (gene.get('duration_slots', 1) or 1) >= 2:
                total_labs += 1
                lab_block_subjects[(gene['section_id'], gene['day_of_week'], gene['time_slot_id'])].add(gene['subject_id'])
                if gene.get('secondary_teacher_id'):
                    co_taught += 1

        if total_labs > 0:
            bonus += (co_taught / total_labs) * 1.5
            diverse_blocks = sum(1 for subjs in lab_block_subjects.values() if len(subjs) >= 2)
            bonus += min(2.0, diverse_blocks * 0.2)
        return bonus


def batch_slots_any(_):
    return set()
