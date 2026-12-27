import logging
import random
from typing import Dict, List, Optional, Tuple

from models.db_models import ClassSession, Room, Section, Subject, Teacher, TimeSlot
from ontology.engine import OntologyEngine
from .chromosome import Chromosome
from .fitness import FitnessEvaluator
from .operations import GeneticOperations

logger = logging.getLogger(__name__)


class GeneticAlgorithmEngine:
    """Hybrid ontology-guided Genetic Algorithm engine for timetable optimization."""

    def __init__(
        self,
        institution_id: str,
        population_size: int = 30,
        generations: int = 40,
        mutation_rate: float = 0.25,
        crossover_rate: float = 0.75,
        elite_ratio: float = 0.2,
        ontology_engine: Optional[OntologyEngine] = None,
    ):
        self.institution_id = institution_id
        self.population_size = population_size
        self.generations = generations
        self.mutation_rate = mutation_rate
        self.crossover_rate = crossover_rate
        self.elite_ratio = elite_ratio

        self.population: List[Chromosome] = []
        self.best_solutions: List[Chromosome] = []
        self.fitness_evaluator: Optional[FitnessEvaluator] = None
        self.genetic_ops: Optional[GeneticOperations] = None
        self.ontology_engine = ontology_engine or OntologyEngine(institution_id)
        self.generation_history: List[Dict] = []

    def initialize(
        self,
        class_sessions: List[ClassSession],
        time_slots: List[TimeSlot],
        rooms: List[Room],
        teachers: List[Teacher],
        seed_plans: Optional[List[List[Dict]]] = None,
        subjects: Optional[List[Subject]] = None,
        sections: Optional[List[Section]] = None,
        teacher_candidates_map: Optional[Dict[str, List[str]]] = None,
        section_home_rooms: Optional[Dict[str, str]] = None,
    ):
        """Initialize GA population from backtracking seeds + constraint-aware random chromosomes."""
        self.fitness_evaluator = FitnessEvaluator(self.ontology_engine)
        self.genetic_ops = GeneticOperations(time_slots, rooms, teachers)

        if subjects is None:
            subject_ids = {cs.subject_id for cs in class_sessions}
            subjects = Subject.query.filter(Subject.id.in_(subject_ids)).all() if subject_ids else []
        if sections is None:
            section_ids = {cs.section_id for cs in class_sessions}
            sections = Section.query.filter(Section.id.in_(section_ids)).all() if section_ids else []

        self.population = []
        self.best_solutions = []
        self.generation_history = []

        for plan in (seed_plans or []):
            chrom = Chromosome.from_plan(
                plan=plan,
                class_sessions=class_sessions,
                time_slots=time_slots,
                rooms=rooms,
                teachers=teachers,
                subjects=subjects,
                sections=sections,
                teacher_candidates_map=teacher_candidates_map,
                section_home_rooms=section_home_rooms,
            )
            self.population.append(chrom)
            if len(self.population) >= self.population_size:
                break

        # Fill remaining population with mutated variants of seeds or random individuals
        while len(self.population) < self.population_size:
            if seed_plans and len(self.population) > 0 and random.random() < 0.7:
                variant = random.choice(self.population[:len(seed_plans)]).copy()
                for _ in range(random.randint(1, 3)):
                    self.genetic_ops.mutate(variant)
                self.population.append(variant)
            else:
                chromosome = Chromosome(
                    class_sessions=class_sessions,
                    time_slots=time_slots,
                    rooms=rooms,
                    teachers=teachers,
                    subjects=subjects,
                    sections=sections,
                    teacher_candidates_map=teacher_candidates_map,
                    section_home_rooms=section_home_rooms,
                )
                chromosome.initialize_random()
                self.population.append(chromosome)

        self._evaluate_population()

    def _evaluate_population(self):
        """Evaluate all chromosomes in the current population."""
        for chromosome in self.population:
            self.fitness_evaluator.evaluate_detailed(chromosome)

    def evolve(self) -> Tuple[List[Chromosome], List[Dict]]:
        """Run GA evolution while preserving feasible elites."""
        for generation in range(self.generations):
            parents = self._selection()

            elite_count = max(1, int(self.population_size * self.elite_ratio))
            sorted_pop = sorted(
                self.population,
                key=lambda x: (x.constraints_violated == 0, x.fitness_score or 0.0),
                reverse=True,
            )
            offspring: List[Chromosome] = [c.copy() for c in sorted_pop[:elite_count]]

            while len(offspring) < self.population_size:
                if len(parents) >= 2 and random.random() < self.crossover_rate:
                    parent1, parent2 = random.sample(parents, 2)
                    child = self.genetic_ops.crossover(parent1, parent2)
                else:
                    child = random.choice(parents).copy()

                if random.random() < self.mutation_rate:
                    self.genetic_ops.mutate(child)

                self.fitness_evaluator.evaluate_detailed(child)
                offspring.append(child)

            self.population = sorted(
                offspring,
                key=lambda x: (x.constraints_violated == 0, x.fitness_score or 0.0),
                reverse=True,
            )[:self.population_size]

            best = self.population[0]
            self.best_solutions.append(best.copy())

            avg_fitness = sum((c.fitness_score or 0.0) for c in self.population) / len(self.population)
            worst_fitness = self.population[-1].fitness_score or 0.0

            self.generation_history.append({
                'generation': generation,
                'best_fitness': best.fitness_score,
                'avg_fitness': round(avg_fitness, 2),
                'worst_fitness': worst_fitness,
                'constraints_violated': best.constraints_violated,
            })

            logger.debug(
                "GA Gen %d: Best=%.2f, Avg=%.2f, Violations=%d",
                generation,
                best.fitness_score or 0.0,
                avg_fitness,
                best.constraints_violated,
            )

            if best.constraints_violated == 0 and (best.fitness_score or 0.0) >= 99.5:
                break

        return self.best_solutions, self.generation_history

    def _selection(self) -> List[Chromosome]:
        """Tournament selection favoring hard-valid chromosomes first."""
        elite_count = max(1, int(self.population_size * self.elite_ratio))
        sorted_pop = sorted(
            self.population,
            key=lambda x: (x.constraints_violated == 0, x.fitness_score or 0.0),
            reverse=True,
        )
        selected = [c.copy() for c in sorted_pop[:elite_count]]

        remaining_count = self.population_size - len(selected)
        for _ in range(remaining_count):
            tournament_size = min(4, len(self.population))
            tournament = random.sample(self.population, tournament_size)
            winner = max(
                tournament,
                key=lambda x: (x.constraints_violated == 0, x.fitness_score or 0.0),
            )
            selected.append(winner.copy())

        return selected

    def get_top_solutions(self, count: int = 5, valid_only: bool = True) -> List[Chromosome]:
        """Return top distinct solutions, enforcing hard validity when valid_only=True."""
        pool = list(self.population) + list(self.best_solutions)
        if valid_only:
            pool = [c for c in pool if c.constraints_violated == 0]
        pool.sort(key=lambda x: (x.constraints_violated == 0, x.fitness_score or 0.0), reverse=True)

        unique: List[Chromosome] = []
        seen_sigs = set()
        for chrom in pool:
            sig = tuple(
                sorted(
                    (
                        g['id'],
                        g.get('day_of_week') or '',
                        g.get('time_slot_id') or '',
                        g.get('room_id') or '',
                        g.get('teacher_id') or '',
                    )
                    for g in chrom.genes
                )
            )
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            unique.append(chrom)
            if len(unique) >= count:
                break
        return unique
