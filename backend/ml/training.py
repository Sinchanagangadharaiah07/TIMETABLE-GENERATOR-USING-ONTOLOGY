from __future__ import annotations

import io
import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List

import joblib
import pandas as pd
from openpyxl import load_workbook
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_score, recall_score
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

BACKEND_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_DIR = BACKEND_DIR.parent
DATASET_PATH = WORKSPACE_DIR / 'Ontology_Timetable_Dataset.csv'
MODEL_DIR = BACKEND_DIR / 'models' / 'ml'
DATA_DIR = BACKEND_DIR / 'data'
MODEL_PATH = MODEL_DIR / 'scheduling_model.joblib'
METADATA_PATH = MODEL_DIR / 'model_metadata.json'
HISTORY_PATH = MODEL_DIR / 'training_history.json'
PREPARED_DATASET_PATH = DATA_DIR / 'validated_training_records.csv'

FEATURE_COLUMNS = [
    'faculty_id', 'subject_code', 'semester', 'subject_type', 'credits',
    'theory_hours', 'lab_hours', 'preference', 'experience_years', 'department'
]


def _read_sheet(path: Path, sheet_name: str) -> pd.DataFrame:
    if path.suffix.lower() in {'.xlsx', '.xlsm'}:
        return pd.read_excel(path, sheet_name=sheet_name)
    try:
        with path.open('rb') as handle:
            header = handle.read(4)
        if header.startswith(b'PK'):
            workbook = load_workbook(io.BytesIO(path.read_bytes()), data_only=True, read_only=True)
            if sheet_name not in workbook.sheetnames:
                return pd.DataFrame()
            rows = list(workbook[sheet_name].iter_rows(values_only=True))
            workbook.close()
            if not rows:
                return pd.DataFrame()
            frame = pd.DataFrame(rows[1:], columns=rows[0])
            return frame.dropna(how='all')
    except Exception:
        return pd.DataFrame()
    return pd.read_csv(path)


def _clean_text(value) -> str:
    if value is None:
        return ''
    if pd.isna(value):
        return ''
    return str(value).strip()


def _clean_number(value):
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r'-?\d+(?:\.\d+)?', str(value))
    if match:
        return float(match.group(0))
    return None


def prepare_real_dataset(dataset_path: Path | None = None) -> Dict:
    """Build labels from real faculty-subject mappings joined to real subject data."""
    path = dataset_path or DATASET_PATH
    if not path.exists():
        return {'status': 'insufficient', 'reason': f'Dataset not found: {path}', 'records': 0, 'valid_records': []}

    mappings = _read_sheet(path, 'faculty_subject')
    subjects = _read_sheet(path, 'subjects')
    faculty = _read_sheet(path, 'faculty')
    if mappings.empty or subjects.empty:
        return {'status': 'insufficient', 'reason': 'Required sheets faculty_subject and subjects are unavailable', 'records': 0, 'valid_records': []}

    mappings.columns = [str(c).strip().lower().replace(' ', '_') for c in mappings.columns]
    subjects.columns = [str(c).strip().lower().replace(' ', '_') for c in subjects.columns]
    faculty.columns = [str(c).strip().lower().replace(' ', '_') for c in faculty.columns]

    frames = mappings.copy()
    subject_join = subjects.add_prefix('subject_')
    faculty_join = faculty.add_prefix('faculty_')

    frames = frames.merge(
        subject_join,
        left_on='subject_code',
        right_on='subject_subject_code',
        how='inner'
    )
    frames = frames.merge(
        faculty_join,
        left_on='faculty_id',
        right_on='faculty_faculty_id',
        how='left'
    )

    records = []
    for _, row in frames.iterrows():
        role = _clean_text(row.get('role')).lower()
        code = _clean_text(row.get('subject_code'))
        teacher = _clean_text(row.get('faculty_id'))
        semester = _clean_text(row.get('subject_semester')).replace('Semester ', '')
        if not role or role not in {'theory', 'lab'} or not code or not teacher:
            continue
        records.append({
            'faculty_id': teacher,
            'subject_code': code,
            'semester': semester,
            'subject_type': _clean_text(row.get('subject_type')),
            'credits': _clean_number(row.get('subject_credits')),
            'theory_hours': _clean_number(row.get('subject_theory_hours')),
            'lab_hours': _clean_number(row.get('subject_lab_hours')),
            'preference': _clean_text(row.get('preference')) or 'Medium',
            'experience_years': _clean_number(row.get('experience_years')),
            'department': _clean_text(row.get('faculty_department')),
            'role': role.title(),
        })

    frame = pd.DataFrame(records)
    if frame.empty:
        return {'status': 'insufficient', 'reason': 'No complete labelled teacher-subject records after validation', 'records': 0, 'valid_records': []}

    frame = frame.replace('', pd.NA).dropna(subset=['faculty_id', 'subject_code', 'semester', 'role'])
    before = len(frame)
    frame = frame.drop_duplicates(FEATURE_COLUMNS + ['role']).reset_index(drop=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    frame.to_csv(PREPARED_DATASET_PATH, index=False)

    counts = {str(k): int(v) for k, v in frame['role'].value_counts().to_dict().items()}
    semester_counts = {str(k): int(v) for k, v in frame['semester'].astype(str).value_counts().sort_index().to_dict().items()}
    subject_type_counts = {str(k): int(v) for k, v in frame['subject_type'].fillna('Unknown').value_counts().to_dict().items()}
    status = 'ready' if len(frame) >= 20 and len(counts) >= 2 and min(counts.values()) >= 5 else 'insufficient'
    reason = None if status == 'ready' else 'Insufficient real labelled data: at least 20 rows and 5 examples per role are required'
    return {
        'status': status,
        'reason': reason,
        'records': int(before),
        'deduplicated_records': int(len(frame)),
        'valid_records': int(len(frame)),
        'class_counts': counts,
        'semester_counts': semester_counts,
        'subject_type_counts': subject_type_counts,
        'prepared_dataset': str(PREPARED_DATASET_PATH),
    }


def train_model(dataset_path: Path | None = None) -> Dict:
    prepared = prepare_real_dataset(dataset_path)
    if prepared['status'] != 'ready':
        return {'status': 'insufficient', 'dataset': prepared, 'metrics': None}

    frame = pd.read_csv(PREPARED_DATASET_PATH)
    X = frame[FEATURE_COLUMNS]
    y = frame['role']

    if y.nunique() < 2:
        return {'status': 'insufficient', 'dataset': prepared, 'metrics': None}

    test_size = max(0.25, 2 / len(frame))
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=test_size, random_state=42, stratify=y
    )

    categorical = [c for c in FEATURE_COLUMNS if X[c].dtype == 'object']
    numerical = [c for c in FEATURE_COLUMNS if c not in categorical]

    preprocessing = ColumnTransformer([
        ('categorical', Pipeline([
            ('imputer', SimpleImputer(strategy='most_frequent')),
            ('encoder', OneHotEncoder(handle_unknown='ignore')),
        ]), categorical),
        ('numerical', Pipeline([
            ('imputer', SimpleImputer(strategy='median')),
        ]), numerical),
    ])

    model = Pipeline([
        ('preprocessing', preprocessing),
        ('classifier', RandomForestClassifier(
            n_estimators=60,
            max_depth=8,
            min_samples_leaf=2,
            random_state=42,
            class_weight='balanced',
        )),
    ])
    model.fit(X_train, y_train)

    baseline = DummyClassifier(strategy='most_frequent')
    baseline.fit(X_train, y_train)

    predictions = model.predict(X_test)
    baseline_predictions = baseline.predict(X_test)
    labels = sorted(y.unique())
    min_class_count = int(y.value_counts().min())
    cv_folds = min(5, min_class_count)
    cv_accuracy = None
    if cv_folds >= 2:
        try:
            cv = StratifiedKFold(n_splits=cv_folds, shuffle=True, random_state=42)
            cv_scores = cross_val_score(model, X, y, cv=cv, scoring='accuracy')
            cv_accuracy = float(cv_scores.mean())
        except Exception:
            cv_accuracy = None

    metrics = {
        'accuracy': float(accuracy_score(y_test, predictions)),
        'cv_accuracy': cv_accuracy,
        'precision': float(precision_score(y_test, predictions, average='weighted', zero_division=0)),
        'recall': float(recall_score(y_test, predictions, average='weighted', zero_division=0)),
        'f1_score': float(f1_score(y_test, predictions, average='weighted', zero_division=0)),
        'confusion_matrix': confusion_matrix(y_test, predictions, labels=labels).tolist(),
        'labels': labels,
        'baseline_accuracy': float(accuracy_score(y_test, baseline_predictions)),
        'test_samples': int(len(y_test)),
        'train_samples': int(len(y_train)),
    }

    # Do not replace a working model unless the candidate is real and usable.
    candidate_acceptable = metrics['accuracy'] >= metrics['baseline_accuracy']
    if not candidate_acceptable:
        return {'status': 'rejected', 'dataset': prepared, 'metrics': metrics,
                'reason': 'Candidate did not outperform the majority-class baseline'}

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    version = datetime.now(timezone.utc).strftime('v%Y%m%d%H%M%S')
    candidate_path = MODEL_DIR / f'{version}.joblib'
    joblib.dump(model, candidate_path, compress=3)

    metadata = {
        'model_version': version,
        'algorithm': 'RandomForestClassifier',
        'trained_at': datetime.now(timezone.utc).isoformat(),
        'feature_columns': FEATURE_COLUMNS,
        'feature_count': len(FEATURE_COLUMNS),
        'training_dataset_size': int(len(frame)),
        'metrics': metrics,
        'dataset_status': prepared,
        'model_file': candidate_path.name,
        'status': 'available',
    }
    candidate_metadata = MODEL_DIR / f'{version}.json'
    candidate_metadata.write_text(json.dumps(metadata, indent=2), encoding='utf-8')

    shutil.copy2(candidate_path, MODEL_PATH)
    METADATA_PATH.write_text(json.dumps(metadata, indent=2), encoding='utf-8')

    history = load_history()
    history.insert(0, metadata)
    HISTORY_PATH.write_text(json.dumps(history[:50], indent=2), encoding='utf-8')

    # Prune old versioned artifacts to keep memory & disk usage low (keep latest 3)
    versioned_joblibs = sorted(MODEL_DIR.glob('v*.joblib'), reverse=True)
    for old_file in versioned_joblibs[3:]:
        old_file.unlink(missing_ok=True)
        old_file.with_suffix('.json').unlink(missing_ok=True)

    _MODEL_CACHE['mtime'] = None
    _MODEL_CACHE['model'] = None
    return {'status': 'trained', 'dataset': prepared, 'metrics': metrics, 'metadata': metadata}


def load_history() -> List[Dict]:
    if HISTORY_PATH.exists():
        try:
            value = json.loads(HISTORY_PATH.read_text(encoding='utf-8'))
            return value if isinstance(value, list) else []
        except Exception:
            return []
    return []


def get_status() -> Dict:
    available = MODEL_PATH.exists() and METADATA_PATH.exists()
    metadata = {}
    if METADATA_PATH.exists():
        try:
            metadata = json.loads(METADATA_PATH.read_text(encoding='utf-8'))
        except Exception:
            metadata = {}
    dataset = prepare_real_dataset()
    return {
        'status': 'trained' if available else ('insufficient' if dataset['status'] != 'ready' else 'not_trained'),
        'model_available': available,
        'training_dataset_size': dataset.get('deduplicated_records', dataset.get('records', 0)),
        'dataset_status': dataset,
        'metadata': metadata,
        'training_history': load_history(),
    }


_MODEL_CACHE = {'mtime': None, 'model': None}


def load_model():
    if not MODEL_PATH.exists():
        _MODEL_CACHE['mtime'] = None
        _MODEL_CACHE['model'] = None
        return None
    mtime = MODEL_PATH.stat().st_mtime
    if _MODEL_CACHE['model'] is not None and _MODEL_CACHE['mtime'] == mtime:
        return _MODEL_CACHE['model']
    model = joblib.load(MODEL_PATH)
    _MODEL_CACHE['mtime'] = mtime
    _MODEL_CACHE['model'] = model
    return model
