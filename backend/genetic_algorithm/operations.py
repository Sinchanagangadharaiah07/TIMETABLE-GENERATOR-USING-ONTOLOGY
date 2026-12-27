import random
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from models.db_models import Room, Teacher, TimeSlot
from .chromosome import Chromosome


class GeneticOperations:
    """Structure-preserving crossover, mutation, and repair operators for timetable chromosomes."""

    def __init__(self, time_slots: List[TimeSlot], rooms: List[Room], teachers: List[Teacher]):
        self.time_slots = time_slots
        self.rooms = rooms
        self.teachers = teachers

    def crossover(self, parent1: Chromosome, parent2: Chromosome) -> Chromosome:
        """Section-aware crossover preserving batch rotation rounds and consistent theory teachers."""
        child = parent1.copy()
        section_ids = sorted({g['section_id'] for g in child.genes})
        if len(section_ids) > 1:
            chosen_from_p2 = {
                sec_id for sec_id in section_ids if random.random() < 0.5
            }
            if not chosen_from_p2 or len(chosen_from_p2) == len(section_ids):
                chosen_from_p2 = {random.choice(section_ids)}

            p2_by_id = {g['id']: g for g in parent2.genes}
            for gene in child.genes:
                if gene['section_id'] in chosen_from_p2 and gene['id'] in p2_by_id:
                    src = p2_by_id[gene['id']]
                    gene['day_of_week'] = src['day_of_week']
                    gene['time_slot_id'] = src['time_slot_id']
                    gene['room_id'] = src['room_id']
                    gene['teacher_id'] = src['teacher_id']
                    gene['secondary_teacher_id'] = src.get('secondary_teacher_id')
                    gene['is_scheduled'] = src.get('is_scheduled', False)
        else:
            # Single-section: inherit subject groups cleanly
            subject_ids = sorted({g['subject_id'] for g in child.genes})
            if len(subject_ids) > 1:
                chosen_subjs = {s for s in subject_ids if random.random() < 0.5}
                p2_by_id = {g['id']: g for g in parent2.genes}
                for gene in child.genes:
                    if gene['subject_id'] in chosen_subjs and gene['id'] in p2_by_id:
                        src = p2_by_id[gene['id']]
                        gene['day_of_week'] = src['day_of_week']
                        gene['time_slot_id'] = src['time_slot_id']
                        gene['room_id'] = src['room_id']
                        gene['teacher_id'] = src['teacher_id']
                        gene['secondary_teacher_id'] = src.get('secondary_teacher_id')
                        gene['is_scheduled'] = src.get('is_scheduled', False)

        self.repair_conflicts(child)
        return child

    def mutate(self, chromosome: Chromosome):
        """Apply conflict-free mutation to improve balance, spread, and room utilization."""
        if not chromosome.genes:
            return
        mutation_type = random.choice([
            'move_theory',
            'move_theory',
            'swap_theory',
            'move_lab_round',
            'rebalance_lab_room',
            'repair',
        ])

        if mutation_type == 'move_theory':
            self._mutate_move_theory(chromosome)
        elif mutation_type == 'swap_theory':
            self._mutate_swap_theory(chromosome)
        elif mutation_type == 'move_lab_round':
            self._mutate_move_lab_round(chromosome)
        elif mutation_type == 'rebalance_lab_room':
            self._mutate_rebalance_lab_room(chromosome)
        else:
            self.repair_conflicts(chromosome)

    def _mutate_move_theory(self, chromosome: Chromosome):
        theory_indices = [
            i for i, g in enumerate(chromosome.genes)
            if not g.get('is_lab') and (g.get('duration_slots', 1) or 1) == 1
        ]
        if not theory_indices:
            return
        gene_index = random.choice(theory_indices)
        gene = chromosome.genes[gene_index]
        old_state = (gene['day_of_week'], gene['time_slot_id'], gene['room_id'], gene['is_scheduled'])

        lecture_rooms = [r for r in chromosome.rooms if (r.room_type or '').lower() != 'lab']
        home_room_id = chromosome.section_home_rooms.get(gene['section_id'])
        cand_rooms = [r for r in lecture_rooms if r.id == home_room_id] + [
            r for r in lecture_rooms if r.id != home_room_id
        ]
        if not cand_rooms:
            return

        days = list(Chromosome.DAYS_OF_WEEK)
        random.shuffle(days)
        slots = list(chromosome.time_slots)
        random.shuffle(slots)

        for day in days:
            for slot in slots:
                for room in cand_rooms[:3]:
                    if chromosome.is_valid_assignment(gene_index, day, slot.id, room.id):
                        gene['day_of_week'] = day
                        gene['time_slot_id'] = slot.id
                        gene['room_id'] = room.id
                        gene['is_scheduled'] = True
                        return

        gene['day_of_week'], gene['time_slot_id'], gene['room_id'], gene['is_scheduled'] = old_state

    def _mutate_swap_theory(self, chromosome: Chromosome):
        by_section = defaultdict(list)
        for i, g in enumerate(chromosome.genes):
            if g.get('is_scheduled') and not g.get('is_lab') and (g.get('duration_slots', 1) or 1) == 1:
                by_section[g['section_id']].append(i)

        eligible_sections = [idxs for idxs in by_section.values() if len(idxs) >= 2]
        if not eligible_sections:
            return
        pool = random.choice(eligible_sections)
        idx1, idx2 = random.sample(pool, 2)
        g1, g2 = chromosome.genes[idx1], chromosome.genes[idx2]
        if g1['subject_id'] == g2['subject_id']:
            return

        old1 = (g1['day_of_week'], g1['time_slot_id'], g1['room_id'])
        old2 = (g2['day_of_week'], g2['time_slot_id'], g2['room_id'])

        g1['is_scheduled'] = False
        g2['is_scheduled'] = False
        ok1 = chromosome.is_valid_assignment(idx1, old2[0], old2[1], old2[2])
        if ok1:
            g1['day_of_week'], g1['time_slot_id'], g1['room_id'] = old2
            g1['is_scheduled'] = True
            ok2 = chromosome.is_valid_assignment(idx2, old1[0], old1[1], old1[2])
            if ok2:
                g2['day_of_week'], g2['time_slot_id'], g2['room_id'] = old1
                g2['is_scheduled'] = True
                return

        g1['day_of_week'], g1['time_slot_id'], g1['room_id'] = old1
        g2['day_of_week'], g2['time_slot_id'], g2['room_id'] = old2
        g1['is_scheduled'] = True
        g2['is_scheduled'] = True

    def _mutate_move_lab_round(self, chromosome: Chromosome):
        """Move an entire simultaneous lab round (all batches at same section/day/slot) together."""
        rounds = defaultdict(list)
        for i, g in enumerate(chromosome.genes):
            if g.get('is_scheduled') and (g.get('is_lab') or (g.get('duration_slots', 1) or 1) >= 2):
                rounds[(g['section_id'], g['day_of_week'], g['time_slot_id'])].append(i)
        if not rounds:
            return
        key = random.choice(list(rounds.keys()))
        indices = rounds[key]
        saved = [
            (
                i,
                chromosome.genes[i]['day_of_week'],
                chromosome.genes[i]['time_slot_id'],
                chromosome.genes[i]['room_id'],
                chromosome.genes[i]['is_scheduled'],
            )
            for i in indices
        ]
        for i in indices:
            chromosome.genes[i]['is_scheduled'] = False

        lab_rooms = [r for r in chromosome.rooms if (r.room_type or '').lower() == 'lab']
        days = list(Chromosome.DAYS_OF_WEEK)
        random.shuffle(days)
        starts = list(chromosome.valid_lab_block_starts)
        random.shuffle(starts)

        for day in days:
            for start_id in starts:
                if (key[0], day, start_id) == key:
                    continue
                placed_all = True
                temp_placed = []
                random.shuffle(lab_rooms)
                for idx in indices:
                    found_room = None
                    for room in lab_rooms:
                        if chromosome.is_valid_assignment(idx, day, start_id, room.id):
                            found_room = room.id
                            break
                    if not found_room:
                        placed_all = False
                        break
                    g = chromosome.genes[idx]
                    g['day_of_week'] = day
                    g['time_slot_id'] = start_id
                    g['room_id'] = found_room
                    g['is_scheduled'] = True
                    temp_placed.append(idx)

                if placed_all:
                    return
                for idx in temp_placed:
                    chromosome.genes[idx]['is_scheduled'] = False

        for i, d, s, r, sched in saved:
            g = chromosome.genes[i]
            g['day_of_week'], g['time_slot_id'], g['room_id'], g['is_scheduled'] = d, s, r, sched

    def _mutate_rebalance_lab_room(self, chromosome: Chromosome):
        lab_indices = [
            i for i, g in enumerate(chromosome.genes)
            if g.get('is_scheduled') and (g.get('is_lab') or (g.get('duration_slots', 1) or 1) >= 2)
        ]
        if not lab_indices:
            return
        idx = random.choice(lab_indices)
        gene = chromosome.genes[idx]
        old_room_id = gene['room_id']
        lab_rooms = [r for r in chromosome.rooms if (r.room_type or '').lower() == 'lab' and r.id != old_room_id]
        random.shuffle(lab_rooms)
        for room in lab_rooms:
            if chromosome.is_valid_assignment(idx, gene['day_of_week'], gene['time_slot_id'], room.id):
                gene['room_id'] = room.id
                return

    def repair_conflicts(self, chromosome: Chromosome):
        """Unschedule conflicting genes and re-place any unscheduled genes into valid slots."""
        for idx, gene in enumerate(chromosome.genes):
            if not gene.get('is_scheduled'):
                continue
            gene['is_scheduled'] = False
            if chromosome.is_valid_assignment(idx, gene['day_of_week'], gene['time_slot_id'], gene['room_id']):
                gene['is_scheduled'] = True
            else:
                gene['day_of_week'] = None
                gene['time_slot_id'] = None
                gene['room_id'] = None

        lab_rooms = [r for r in chromosome.rooms if (r.room_type or '').lower() == 'lab']
        lecture_rooms = [r for r in chromosome.rooms if (r.room_type or '').lower() != 'lab']

        for idx, gene in enumerate(chromosome.genes):
            if gene.get('is_scheduled'):
                continue
            is_lab = bool(gene.get('is_lab')) or (gene.get('duration_slots', 1) or 1) >= 2
            starts = list(chromosome.valid_lab_block_starts) if is_lab else [s.id for s in chromosome.time_slots]
            rooms = list(lab_rooms) if is_lab else sorted(
                lecture_rooms,
                key=lambda r: (0 if r.id == chromosome.section_home_rooms.get(gene['section_id']) else 1, r.room_number or ''),
            )
            days = list(Chromosome.DAYS_OF_WEEK)
            random.shuffle(days)
            random.shuffle(starts)

            placed = False
            for day in days:
                if placed:
                    break
                for sid in starts:
                    if placed:
                        break
                    for room in rooms:
                        if chromosome.is_valid_assignment(idx, day, sid, room.id):
                            gene['day_of_week'] = day
                            gene['time_slot_id'] = sid
                            gene['room_id'] = room.id
                            gene['is_scheduled'] = True
                            placed = True
                            break
