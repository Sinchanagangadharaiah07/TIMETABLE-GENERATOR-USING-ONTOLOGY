from __future__ import annotations

from typing import Dict, List

import pandas as pd

from .training import FEATURE_COLUMNS, load_model


class SchedulingMLGuide:
    """Provides soft recommendations only. All hard constraints remain in the validator."""

    def __init__(self):
        self.model = load_model()

    def recommend_teacher_role(self, subject: Dict) -> Dict:
        if not self.model:
            return {'available': False, 'reason': 'No trained model is available', 'recommendations': []}

        faculty_ids = subject.get('faculty_ids') or []
        if not faculty_ids:
            return {'available': True, 'recommendations': []}

        rows = []
        for faculty_id in faculty_ids:
            row = {
                'faculty_id': faculty_id,
                'subject_code': subject.get('subject_code', ''),
                'semester': str(subject.get('semester', '')),
                'subject_type': subject.get('subject_type', ''),
                'credits': subject.get('credits'),
                'theory_hours': subject.get('theory_hours'),
                'lab_hours': subject.get('lab_hours'),
                'preference': subject.get('preference', 'Medium'),
                'experience_years': subject.get('experience_years'),
                'department': subject.get('department', ''),
            }
            rows.append(row)

        frame = pd.DataFrame(rows)
        for column in FEATURE_COLUMNS:
            if column not in frame:
                frame[column] = None

        probabilities = self.model.predict_proba(frame[FEATURE_COLUMNS])
        classes = list(self.model.classes_) if hasattr(self.model, 'classes_') else []
        recommendations = []
        for index, faculty_id in enumerate(faculty_ids):
            scores = {str(label): float(probabilities[index][pos]) for pos, label in enumerate(classes)}
            recommendations.append({'faculty_id': faculty_id, 'scores': scores})
        recommendations.sort(key=lambda item: max(item['scores'].values(), default=0), reverse=True)
        return {'available': True, 'recommendations': recommendations}

    def recommend_slots(self, subject_type: str, day: str = '', time_slot: str = '') -> Dict:
        """No historical allocation labels exist, so slot prediction is intentionally unavailable."""
        return {
            'available': False,
            'reason': 'No validated historical timetable allocations were found; slot recommendations are not trained',
            'subject_type': subject_type,
            'day': day,
            'time_slot': time_slot,
        }
