import logging
import os
import tempfile
import uuid
from pathlib import Path

from owlready2 import World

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
    UnavailableSlot,
)


logger = logging.getLogger(__name__)


class OntologySyncError(RuntimeError):
    pass


class StagedOntologyUpdate:
    def __init__(self, ontology_path: Path, staged_path: Path, original_content: bytes):
        self.ontology_path = ontology_path
        self.staged_path = staged_path
        self.original_content = original_content
        self.backup_path = None
        self.installed = False

    def install(self):
        backup_path = self.ontology_path.with_name(
            f'.{self.ontology_path.name}.{uuid.uuid4().hex}.backup'
        )
        backup_path.write_bytes(self.original_content)
        try:
            os.replace(self.staged_path, self.ontology_path)
        except Exception:
            backup_path.unlink(missing_ok=True)
            raise
        self.backup_path = backup_path
        self.installed = True

    def rollback(self):
        if self.installed and self.backup_path and self.backup_path.exists():
            os.replace(self.backup_path, self.ontology_path)
        self.staged_path.unlink(missing_ok=True)
        self.installed = False

    def finalize(self):
        self.staged_path.unlink(missing_ok=True)
        if self.backup_path:
            self.backup_path.unlink(missing_ok=True)
        self.installed = False


class OntologySynchronizer:
    @classmethod
    def stage_institution(cls, institution_id: str, ontology_path=None) -> StagedOntologyUpdate:
        if ontology_path is None:
            ontology_path = Path(__file__).resolve().with_name('academic-timetable.owl')
        ontology_path = Path(ontology_path).resolve()
        if not ontology_path.is_file():
            raise OntologySyncError('The configured academic timetable ontology file is missing.')

        original_content = ontology_path.read_bytes()
        descriptor, staged_name = tempfile.mkstemp(
            prefix=f'.{ontology_path.stem}.',
            suffix=ontology_path.suffix,
            dir=ontology_path.parent,
        )
        os.close(descriptor)
        staged_path = Path(staged_name)

        world = World()
        try:
            ontology = world.get_ontology(str(ontology_path)).load()
            namespace = ontology.get_namespace(ontology.base_iri)
            cls._synchronize_entities(namespace, institution_id)
            ontology.save(file=str(staged_path), format='rdfxml')
            return StagedOntologyUpdate(ontology_path, staged_path, original_content)
        except Exception as exc:
            staged_path.unlink(missing_ok=True)
            raise OntologySyncError('The academic timetable ontology could not be synchronized.') from exc
        finally:
            world.close()

    @classmethod
    def _synchronize_entities(cls, namespace, institution_id: str):
        teachers = Teacher.query.join(Department).filter(
            Department.institution_id == institution_id
        ).all()
        subjects = Subject.query.join(Department).filter(
            Department.institution_id == institution_id
        ).all()
        sections = Section.query.join(Semester).filter(
            Semester.institution_id == institution_id
        ).all()
        rooms = Room.query.filter_by(institution_id=institution_id).all()
        time_slots = TimeSlot.query.filter_by(institution_id=institution_id).all()

        teacher_individuals = {
            teacher.id: cls._individual(namespace, 'Teacher', teacher.id)
            for teacher in teachers
        }
        subject_individuals = {
            subject.id: cls._individual(namespace, 'Subject', subject.id)
            for subject in subjects
        }
        section_individuals = {
            section.id: cls._individual(namespace, 'Section', section.id)
            for section in sections
        }
        room_individuals = {
            room.id: cls._individual(namespace, 'Room', room.id)
            for room in rooms
        }
        time_slot_individuals = {
            slot.id: cls._individual(namespace, 'TimeSlot', slot.id)
            for slot in time_slots
        }

        for teacher in teachers:
            individual = teacher_individuals[teacher.id]
            cls._set_data(individual, 'teacherName', f'{teacher.user.first_name or ""} {teacher.user.last_name or ""}'.strip())
            cls._set_data(individual, 'teacherEmail', teacher.user.email)
            cls._set_data(individual, 'maxHoursPerDay', teacher.max_hours_per_day)
            for subject in teacher.subjects:
                subject_individual = subject_individuals.get(subject.id)
                if subject_individual:
                    cls._append_relation(individual, 'teaches', subject_individual)
            for unavailable in teacher.unavailable_slots:
                slot_id = f'unavailable_{unavailable.id}'
                slot_individual = cls._individual(namespace, 'TimeSlot', slot_id)
                cls._set_data(slot_individual, 'startTime', unavailable.start_time.strftime('%H:%M'))
                cls._set_data(slot_individual, 'endTime', unavailable.end_time.strftime('%H:%M'))
                cls._set_data(slot_individual, 'dayOfWeek', unavailable.day_of_week)
                cls._append_relation(individual, 'unavailableOn', slot_individual)

        for subject in subjects:
            individual = subject_individuals[subject.id]
            cls._set_data(individual, 'subjectCode', subject.code)
            cls._set_data(individual, 'subjectName', subject.name)
            cls._set_data(individual, 'credits', subject.credits)
            cls._set_data(individual, 'hoursPerWeek', subject.hours_per_week)

        cls._ensure_section_subject_property(namespace)
        for section in sections:
            individual = section_individuals[section.id]
            cls._set_data(individual, 'sectionName', section.name)
            cls._set_data(individual, 'studentCount', section.student_count)
            for subject in section.subjects:
                subject_individual = subject_individuals.get(subject.id)
                if subject_individual:
                    cls._append_relation(individual, 'includesSubject', subject_individual)

        for room in rooms:
            individual = room_individuals[room.id]
            cls._set_data(individual, 'roomNumber', room.room_number)
            cls._set_data(individual, 'roomCapacity', room.capacity)
            cls._set_data(individual, 'roomType', room.room_type)

        for slot in time_slots:
            individual = time_slot_individuals[slot.id]
            cls._set_data(individual, 'startTime', slot.start_time.strftime('%H:%M'))
            cls._set_data(individual, 'endTime', slot.end_time.strftime('%H:%M'))

        cls._synchronize_sessions(
            namespace,
            institution_id,
            teacher_individuals,
            subject_individuals,
            section_individuals,
            room_individuals,
            time_slot_individuals,
        )

    @staticmethod
    def _individual(namespace, class_name: str, identifier: str):
        entity_class = getattr(namespace, class_name, None)
        if entity_class is None:
            raise OntologySyncError(f'The ontology does not define the {class_name} class.')
        safe_identifier = ''.join(character if character.isalnum() else '_' for character in identifier)
        return entity_class(f'{class_name}_{safe_identifier}')

    @staticmethod
    def _set_data(individual, property_name: str, value):
        if value is None:
            return
        current = getattr(individual, property_name)
        if isinstance(current, list):
            current[:] = [value]
        else:
            setattr(individual, property_name, value)

    @staticmethod
    def _append_relation(individual, property_name: str, target):
        related = getattr(individual, property_name)
        if target not in related:
            related.append(target)

    @staticmethod
    def _ensure_section_subject_property(namespace):
        property_name = 'includesSubject'
        if getattr(namespace, property_name, None) is not None:
            return
        from owlready2 import ObjectProperty

        property_class = type(
            property_name,
            (ObjectProperty,),
            {
                'namespace': namespace,
                'domain': [namespace.Section],
                'range': [namespace.Subject],
            },
        )
        setattr(namespace, property_name, property_class)

    @classmethod
    def _synchronize_sessions(
        cls,
        namespace,
        institution_id,
        teacher_individuals,
        subject_individuals,
        section_individuals,
        room_individuals,
        time_slot_individuals,
    ):
        sessions = ClassSession.query.join(Timetable).filter(
            Timetable.institution_id == institution_id
        ).all()
        for session in sessions:
            individual = cls._individual(namespace, 'ClassSession', session.id)
            subject = subject_individuals.get(session.subject_id)
            section = section_individuals.get(session.section_id)
            teacher = teacher_individuals.get(session.teacher_id)
            room = room_individuals.get(session.room_id)
            time_slot = time_slot_individuals.get(session.time_slot_id)
            if subject:
                cls._append_relation(individual, 'hasSubject', subject)
            if section:
                cls._append_relation(individual, 'belongsToSection', section)
                cls._append_relation(individual, 'hasSection', section)
            if teacher:
                cls._append_relation(individual, 'assignedToTeacher', teacher)
            if room:
                cls._append_relation(individual, 'assignedToRoom', room)
            if time_slot:
                cls._append_relation(individual, 'hasTimeSlot', time_slot)
