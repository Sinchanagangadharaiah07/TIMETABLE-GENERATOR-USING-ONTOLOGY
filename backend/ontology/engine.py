"""
Enhanced Ontology Engine
Integrates with OWL ontology from Protégé
"""

import logging
import math
from typing import List, Dict, Tuple, Optional, Set
from datetime import time
from models.db_models import (
    Teacher, Room, TimeSlot, Section, Subject, 
    UnavailableSlot, RoomAvailability, ClassSession
)
from .owl_loader import OWLOntologyLoader
from timetable.requirements import is_project_subject

logger = logging.getLogger(__name__)

class OntologyEngine:
    """
    Core Ontology Engine - Connected to Protégé OWL
    
    This engine uses the OWL ontology to:
    1. Define and validate constraints
    2. Check entity relationships
    3. Enforce domain rules
    """
    
    def __init__(self, institution_id: str, owl_file_path: str = None):
        self.institution_id = institution_id
        
        # ✅ LOAD OWL ONTOLOGY
        logger.info("🔗 [ONTOLOGY] Initializing OWL Ontology Engine...")
        self.owl_loader = OWLOntologyLoader(owl_file_path)
        
        # Extract constraints from OWL
        self.hard_constraints = self.owl_loader.get_hard_constraints()
        self.soft_constraints = self.owl_loader.get_soft_constraints()
        self.hard_constraint_names: Set[str] = {c['name'] for c in self.hard_constraints}
        self.soft_constraint_names: Set[str] = {c['name'] for c in self.soft_constraints}
        
        logger.info(f"✅ [ONTOLOGY] Loaded {len(self.hard_constraints)} hard constraints")
        logger.info(f"✅ [ONTOLOGY] Loaded {len(self.soft_constraints)} soft constraints")

    def has_hard_constraint(self, name: str) -> bool:
        """Return True if the named HardConstraint is active in the OWL ontology."""
        return name in self.hard_constraint_names

    def has_soft_constraint(self, name: str) -> bool:
        """Return True if the named SoftConstraint is active in the OWL ontology."""
        return name in self.soft_constraint_names

    @staticmethod
    def _expanded_slot_ids(cls, slot_index_by_id: Optional[Dict[str, int]] = None,
                           ordered_slots: Optional[List[TimeSlot]] = None) -> List[str]:
        slot_id = getattr(cls, 'time_slot_id', None)
        if not slot_id:
            return []
        duration = max(1, int(getattr(cls, 'duration_slots', 1) or 1))
        if slot_index_by_id and ordered_slots and slot_id in slot_index_by_id:
            idx = slot_index_by_id[slot_id]
            return [ts.id for ts in ordered_slots[idx: idx + duration]]
        return [slot_id]
    
    # ========================================
    # HARD CONSTRAINTS (from OWL)
    # ========================================
    
    def check_no_teacher_conflict(self, teacher: Teacher, day: str, 
                                  time_slot: TimeSlot, existing_classes: List,
                                  duration_slots: int = 1,
                                  slot_index_by_id: Optional[Dict[str, int]] = None,
                                  ordered_slots: Optional[List[TimeSlot]] = None) -> bool:
        """
        ✅ OWL CONSTRAINT: NoTeacherConflict
        Teacher cannot teach multiple classes at same time (primary or secondary).
        """
        if not self.has_hard_constraint('NoTeacherConflict'):
            return True

        target_slots = {time_slot.id}
        if slot_index_by_id and ordered_slots and time_slot.id in slot_index_by_id:
            idx = slot_index_by_id[time_slot.id]
            target_slots = {ts.id for ts in ordered_slots[idx: idx + max(1, duration_slots)]}
        
        for cls in existing_classes:
            if getattr(cls, 'day_of_week', None) != day:
                continue
            teacher_ids = {getattr(cls, 'teacher_id', None), getattr(cls, 'secondary_teacher_id', None)} - {None}
            if teacher.id not in teacher_ids:
                continue
            cls_slots = self._expanded_slot_ids(cls, slot_index_by_id, ordered_slots)
            if any(sid in target_slots for sid in cls_slots):
                return False
        
        return True
    
    def check_no_room_conflict(self, room: Room, day: str, 
                               time_slot: TimeSlot, existing_classes: List,
                               duration_slots: int = 1,
                               slot_index_by_id: Optional[Dict[str, int]] = None,
                               ordered_slots: Optional[List[TimeSlot]] = None) -> bool:
        """
        ✅ OWL CONSTRAINT: NoRoomConflict
        Room cannot host multiple classes at same time.
        """
        if not self.has_hard_constraint('NoRoomConflict'):
            return True

        target_slots = {time_slot.id}
        if slot_index_by_id and ordered_slots and time_slot.id in slot_index_by_id:
            idx = slot_index_by_id[time_slot.id]
            target_slots = {ts.id for ts in ordered_slots[idx: idx + max(1, duration_slots)]}
        
        for cls in existing_classes:
            if getattr(cls, 'day_of_week', None) != day:
                continue
            if getattr(cls, 'room_id', None) != room.id:
                continue
            cls_slots = self._expanded_slot_ids(cls, slot_index_by_id, ordered_slots)
            if any(sid in target_slots for sid in cls_slots):
                return False
        
        return True
    
    def check_no_section_conflict(self, section: Section, day: str, 
                                  time_slot: TimeSlot, existing_classes: List,
                                  batch: Optional[str] = None,
                                  duration_slots: int = 1,
                                  slot_index_by_id: Optional[Dict[str, int]] = None,
                                  ordered_slots: Optional[List[TimeSlot]] = None) -> bool:
        """
        ✅ OWL CONSTRAINT: NoSectionConflict
        Section cannot have simultaneous full-section classes, nor a full-section class
        overlapping batch labs; distinct lab batches of the same section may run concurrently.
        """
        if not self.has_hard_constraint('NoSectionConflict'):
            return True

        target_slots = {time_slot.id}
        if slot_index_by_id and ordered_slots and time_slot.id in slot_index_by_id:
            idx = slot_index_by_id[time_slot.id]
            target_slots = {ts.id for ts in ordered_slots[idx: idx + max(1, duration_slots)]}
        norm_batch = (batch or '').strip().upper()
        
        for cls in existing_classes:
            if getattr(cls, 'section_id', None) != section.id or getattr(cls, 'day_of_week', None) != day:
                continue
            cls_slots = self._expanded_slot_ids(cls, slot_index_by_id, ordered_slots)
            if not any(sid in target_slots for sid in cls_slots):
                continue
            cls_batch = (getattr(cls, 'batch', None) or '').strip().upper()
            if not norm_batch or not cls_batch or norm_batch == cls_batch:
                return False
        
        return True
    
    def check_room_capacity(self, room: Room, section: Section, batch: Optional[str] = None) -> bool:
        """
        ✅ OWL CONSTRAINT: RoomCapacityConstraint
        Room.capacity >= required student count (full section for theory, batch size for labs).
        """
        if not self.has_hard_constraint('RoomCapacityConstraint'):
            return True

        required = section.student_count or 0
        if (batch or '').strip():
            batch_count = len(getattr(section, 'student_batches', None) or []) or 3
            required = math.ceil(required / max(1, batch_count))
        return (room.capacity or 0) >= required
    
    def check_room_type_match(self, room: Room, subject: Subject, is_lab_session: Optional[bool] = None) -> bool:
        """
        ✅ OWL CONSTRAINT: RoomTypeConstraint
        Lab sessions require lab rooms; theory sessions require non-lab rooms.
        """
        if not self.has_hard_constraint('RoomTypeConstraint'):
            return True

        requires_lab_room = bool(is_lab_session) if is_lab_session is not None else (
            bool(subject.requires_lab) and not is_project_subject(subject)
        )
        room_type = (room.room_type or '').strip().lower()
        if requires_lab_room:
            return room_type == 'lab'
        return room_type != 'lab'
    
    def check_teacher_availability(self, teacher: Teacher, day: str, 
                                   time_slot: TimeSlot) -> bool:
        """
        ✅ OWL CONSTRAINT: TeacherAvailabilityConstraint
        Teacher must be available (not on leave, not in unavailable slots).
        """
        if not self.has_hard_constraint('TeacherAvailabilityConstraint'):
            return True
        
        if teacher.is_on_leave:
            return False

        unavail_list = getattr(teacher, 'unavailable_slots', None)
        if unavail_list is None:
            unavail_list = UnavailableSlot.query.filter_by(
                teacher_id=teacher.id,
                day_of_week=day
            ).all()

        for unavailable in unavail_list:
            if (unavailable.day_of_week or '').lower() != (day or '').lower():
                continue
            if unavailable.start_time < time_slot.end_time and unavailable.end_time > time_slot.start_time:
                return False
        
        return True

    def check_teacher_subject_eligibility(self, teacher: Teacher, subject: Subject) -> bool:
        """
        ✅ OWL RELATIONSHIP: Teacher → teaches → Subject
        Teacher must be allocated/qualified to teach the subject.
        """
        if not teacher or not subject:
            return False
        return any(item.id == subject.id for item in (teacher.subjects or []))
    
    # ========================================
    # SOFT CONSTRAINTS (from OWL)
    # ========================================
    
    def check_teacher_preferences(self, teacher: Teacher, time_slot: TimeSlot) -> float:
        """
        ✅ OWL CONSTRAINT: PreferenceConstraint (Soft)
        Respect teacher morning/evening preferences
        
        Ontology Properties:
        Teacher.prefersMorning (datatype: boolean)
        Teacher.prefersEvening (datatype: boolean)
        TimeSlot.startTime (datatype: time)
        
        Returns penalty (0.0 = no penalty, 1.0 = full penalty)
        """
        constraint = next((c for c in self.soft_constraints if c['name'] == 'PreferenceConstraint'), None)
        
        if not constraint:
            logger.debug("PreferenceConstraint not found in ontology")
            return 0.0
        
        logger.debug(f"🔍 [ONTOLOGY] Checking: {constraint['name']} (Soft)")
        
        morning_boundary = 12  # 12:00 noon
        is_morning = time_slot.start_time.hour < morning_boundary
        
        if is_morning and not teacher.prefers_morning:
            logger.debug(f"   ⚠️  Soft violation: Teacher prefers non-morning but assigned morning")
            return 1.0
        elif not is_morning and not teacher.prefers_evening:
            logger.debug(f"   ⚠️  Soft violation: Teacher prefers non-evening but assigned evening")
            return 1.0
        
        logger.debug(f"   ✅ Preference satisfied")
        return 0.0
    
    def check_balanced_workload(self, teacher: Teacher, proposed_hours: float) -> float:
        """
        ✅ OWL CONSTRAINT: BalancedWorkloadConstraint (Soft)
        Balance workload across teachers
        
        Ontology Properties:
        Teacher.maxHoursPerDay (datatype: integer)
        Teacher.maxHoursPerWeek (datatype: integer)
        
        Returns penalty for imbalance
        """
        constraint = next((c for c in self.soft_constraints if c['name'] == 'BalancedWorkloadConstraint'), None)
        
        if not constraint:
            logger.debug("BalancedWorkloadConstraint not found in ontology")
            return 0.0
        
        logger.debug(f"🔍 [ONTOLOGY] Checking: {constraint['name']} (Soft)")
        
        # Penalty for exceeding comfortable hours
        comfortable_max = teacher.max_hours_per_week * 0.8
        
        if proposed_hours > comfortable_max:
            penalty = (proposed_hours - comfortable_max) / teacher.max_hours_per_week
            logger.debug(f"   ⚠️  Soft violation: Workload imbalance penalty={penalty:.2f}")
            return penalty
        
        logger.debug(f"   ✅ Workload balanced")
        return 0.0
    
    # ========================================
    # VALIDATION METHODS
    # ========================================
    
    def validate_resources(
        self,
        class_sessions: List[ClassSession],
        time_slots: List[TimeSlot],
        rooms: List[Room],
        teachers: List[Teacher],
        subjects_by_id: Optional[Dict[str, Subject]] = None,
        sections_by_id: Optional[Dict[str, Section]] = None,
    ) -> Dict:
        """
        Comprehensive validation against OWL ontology (supports transient unattached ClassSession objects).
        """
        logger.info("\n🔗 [ONTOLOGY] Running comprehensive resource validation...")
        errors = []
        teachers_by_id = {t.id: t for t in teachers}
        subjects_by_id = dict(subjects_by_id or {})
        sections_by_id = dict(sections_by_id or {})

        lab_subjects = []
        for cls in class_sessions:
            subj = cls.subject or subjects_by_id.get(cls.subject_id)
            teacher = cls.teacher or teachers_by_id.get(cls.teacher_id)
            section = cls.section or sections_by_id.get(cls.section_id)
            if not subj or not teacher or not section:
                errors.append(f"Class {cls.id}: Missing required attributes from ontology")
                logger.warning(f"   ❌ {errors[-1]}")
                continue
            if getattr(subj, 'requires_lab', False) and not is_project_subject(subj):
                lab_subjects.append(subj)
            if getattr(subj, 'teachers', None) and not self.check_teacher_subject_eligibility(teacher, subj):
                email = teacher.user.email if getattr(teacher, 'user', None) else teacher.id
                errors.append(f"Teacher {email} not qualified for {subj.name}")
                logger.warning(f"   ❌ {errors[-1]}")

        lab_rooms = [r for r in rooms if (r.room_type or '').lower() == 'lab']
        if lab_subjects and not lab_rooms:
            errors.append("Lab subjects exist but no lab rooms available")
            logger.warning(f"   ❌ {errors[-1]}")

        logger.info(f"✅ [ONTOLOGY] Validation complete: {len(errors)} errors found")
        return {
            'valid': len(errors) == 0,
            'errors': errors
        }
    
    def validate_entity_against_ontology(self, entity_type: str, attributes: Dict) -> Tuple[bool, List[str]]:
        """
        Validate entity properties against OWL ontology
        
        Example:
        validate_entity_against_ontology('Teacher', {
            'maxHoursPerDay': 6,
            'prefersEvening': True
        })
        """
        logger.debug(f"🔍 [ONTOLOGY] Validating {entity_type} against OWL")
        
        errors = []
        
        # Get class from OWL
        class_info = self.owl_loader.get_class(entity_type)
        if not class_info:
            errors.append(f"Entity type '{entity_type}' not found in OWL ontology")
            return False, errors
        
        # Get applicable properties
        applicable_properties = [p for p in self.owl_loader.get_all_properties().values()
                               if entity_type in p.get('domain', [])]
        
        # Validate each attribute
        for attr_name, attr_value in attributes.items():
            # Check if property exists in OWL
            matching_props = [p for p in applicable_properties if p['name'] == attr_name]
            if not matching_props:
                logger.warning(f"   ⚠️  Property '{attr_name}' not defined in OWL for {entity_type}")
                continue
            
            prop = matching_props[0]
            
            # Validate value type based on range
            if prop['type'] == 'data' and prop['range']:
                range_type = prop['range'][0]
                
                if range_type == 'integer' and not isinstance(attr_value, int):
                    errors.append(f"Property '{attr_name}' must be integer, got {type(attr_value)}")
                elif range_type == 'boolean' and not isinstance(attr_value, bool):
                    errors.append(f"Property '{attr_name}' must be boolean, got {type(attr_value)}")
        
        return len(errors) == 0, errors
    
    def get_ontology_info(self) -> Dict:
        """Get ontology information"""
        return {
            'classes': len(self.owl_loader.get_all_classes()),
            'properties': len(self.owl_loader.get_all_properties()),
            'hard_constraints': len(self.hard_constraints),
            'soft_constraints': len(self.soft_constraints),
            'constraints': {
                'hard': self.hard_constraints,
                'soft': self.soft_constraints
            }
        }
    
    def print_ontology_summary(self):
        """Print ontology summary"""
        self.owl_loader.print_ontology_info()
