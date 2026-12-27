"""Import a relational workbook into an isolated database and validate generated schedules."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app  # noqa: E402
from csv_handler.excel_table_parser import ExcelTableParser  # noqa: E402
from csv_handler.unified_importer import UnifiedCSVImporter  # noqa: E402
from extensions import db  # noqa: E402
from models.db_models import Institution, Semester, Timetable  # noqa: E402
from timetable.generator import TimetableGenerator  # noqa: E402


def validate_workbook(dataset_path: Path) -> dict:
    parsed = ExcelTableParser.parse_relational_workbook(str(dataset_path))
    if not parsed.get('is_relational_workbook'):
        raise ValueError('The supplied file was not recognized as a relational timetable workbook.')
    if parsed.get('errors'):
        raise ValueError(json.dumps(parsed['errors'], indent=2))

    app = create_app('testing')
    with app.app_context():
        db.drop_all()
        db.create_all()
        institution = Institution(
            name='Workbook Validation',
            code='WBVALID',
            email='workbook-validation@example.invalid',
        )
        db.session.add(institution)
        db.session.flush()
        import_result = UnifiedCSVImporter.import_workbook_dataset(institution.id, parsed)
        db.session.commit()

        results = []
        for semester_number in (3, 5, 7):
            semester = Semester.query.filter_by(
                institution_id=institution.id,
                semester_number=semester_number,
            ).first()
            if not semester:
                results.append({
                    'semester': semester_number,
                    'status': 'rejected',
                    'error': 'Semester was not imported.',
                })
                continue
            try:
                generated = TimetableGenerator(institution.id, semester.id).generate(num_solutions=1)
            except Exception as exc:  # Report infeasibility rather than hiding it.
                db.session.rollback()
                results.append({
                    'semester': semester_number,
                    'status': 'rejected',
                    'error': str(exc),
                })
                continue

            timetable = generated[0]
            results.append({
                'semester': semester_number,
                'status': 'valid' if timetable.get('hard_constraint_valid') else 'rejected',
                'timetable_id': timetable.get('id'),
                'fitness_score': timetable.get('fitness_score'),
                'hard_constraint_valid': timetable.get('hard_constraint_valid'),
                'conflict_count': timetable.get('constraint_violations'),
                'conflicts': timetable.get('validation_report', []),
                'sections': timetable.get('section_reports', []),
                'session_count': len(timetable.get('sessions', [])),
            })
            # The generator commits each generated timetable itself. Explicitly
            # remove that semester's output before the next isolated run so a
            # validation for Semester 7 is not constrained by Semester 3/5
            # schedules created earlier in this same report run.
            Timetable.query.filter_by(
                institution_id=institution.id,
                semester_id=semester.id,
            ).delete(synchronize_session=False)
            db.session.commit()

        return {
            'dataset': str(dataset_path.resolve()),
            'import': import_result,
            'results': results,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--markdown-output', type=Path)
    args = parser.parse_args()

    report = validate_workbook(args.dataset)
    serialized = json.dumps(report, indent=2, ensure_ascii=False, default=str)
    if args.output:
        args.output.write_text(serialized, encoding='utf-8')
    if args.markdown_output:
        args.markdown_output.write_text(render_markdown(report), encoding='utf-8')
    print(serialized)
    return 0 if all(item.get('status') == 'valid' for item in report['results']) else 1


def render_markdown(report: dict) -> str:
    lines = [
        '# Timetable generation validation',
        '',
        f"Source dataset: `{report['dataset']}`",
        '',
        'Each schedule was generated from the relational workbook in an isolated in-memory database. '
        'No timetable from the reference workbook was imported as generated output.',
        '',
        '| Semester | Result | Sessions | Hard conflicts | Fitness |',
        '|---:|---|---:|---:|---:|',
    ]
    for result in report['results']:
        lines.append(
            f"| {result['semester']} | {result['status']} | {result.get('session_count', '—')} "
            f"| {result.get('conflict_count', '—')} | {result.get('fitness_score', '—')} |"
        )
    for result in report['results']:
        lines.extend(['', f"## Semester {result['semester']}: {result['status']}", ''])
        if result.get('error'):
            lines.extend([f"Generation rejected: {result['error']}", ''])
            continue
        lines.extend([
            '| Section | Subject | Theory required | Theory generated | Lab required per batch | Lab per batch | Status |',
            '|---|---|---:|---:|---:|---|---|',
        ])
        for section in result.get('sections', []):
            for code, hours in section.get('subjects', {}).items():
                lab_per_batch = ', '.join(
                    f'{batch}: {value}' for batch, value in hours.get('lab_hours_per_batch', {}).items()
                ) or '—'
                valid = (
                    hours.get('theory_hours') == hours.get('required_theory_hours')
                    and not any(hours.get('missing_lab_hours_per_batch', {}).values())
                    and not hours.get('validation_error')
                )
                lines.append(
                    f"| {section.get('section', '?')} | {code} | {hours.get('required_theory_hours', '—')} "
                    f"| {hours.get('theory_hours', '—')} | {hours.get('required_lab_hours_per_batch', 0)} "
                    f"| {lab_per_batch} | {'PASS' if valid else 'FAIL'} |"
                )
        conflicts = result.get('conflicts', [])
        lines.extend(['', '### Conflict validation', ''])
        if not conflicts:
            lines.append('No hard-constraint violations reported.')
        else:
            for conflict in conflicts:
                lines.append(f"- **{conflict.get('type', 'violation')}**: {conflict.get('message', conflict)}")
        lines.append('')
    return '\n'.join(lines)


if __name__ == '__main__':
    raise SystemExit(main())
