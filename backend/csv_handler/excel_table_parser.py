import csv
import gc
from difflib import get_close_matches
import io
import math
import os
import re
from datetime import datetime, time
from typing import Dict, List, Optional
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException


class ExcelParseError(ValueError):
    pass


class ExcelTableParser:
    DATASET_SHEET_ALIASES = {
        'batches': 'batches',
        'batch': 'batches',
        'batch_details': 'batches',
        'classrooms': 'classrooms',
        'rooms': 'classrooms',
        'room': 'classrooms',
        'faculty': 'faculty',
        'teachers': 'faculty',
        'teacher': 'faculty',
        'faculty_availability': 'faculty_availability',
        'teacher_availability': 'faculty_availability',
        'faculty_subject': 'faculty_subject',
        'faculty_subjects': 'faculty_subject',
        'faculty_subject_mapping': 'faculty_subject',
        'teacher_subject': 'faculty_subject',
        'teacher_subject_mapping': 'faculty_subject',
        'programs': 'programs',
        'program': 'programs',
        'room_availability': 'room_availability',
        'sections': 'sections',
        'section': 'sections',
        'semester_subjects': 'semester_subjects',
        'subjects_by_semester': 'semester_subjects',
        'subjects': 'subjects',
        'subject': 'subjects',
        'timetable_slots': 'timetable_slots',
        'time_slots': 'timetable_slots',
        'timeslots': 'timetable_slots',
    }
    DATASET_COLUMN_ALIASES = {
        'facultyid': 'faculty_id',
        'teacherid': 'faculty_id',
        'facultyname': 'faculty_name',
        'teachername': 'faculty_name',
        'name': 'faculty_name',
        'departmentcode': 'department',
        'dept': 'department',
        'deptcode': 'department',
        'sem': 'semester',
        'semesternumber': 'semester',
        'sectionname': 'section',
        'sectionid': 'section_id',
        'batchid': 'batch_id',
        'batchname': 'batch',
        'subjectcode': 'subject_code',
        'coursecode': 'subject_code',
        'subjectname': 'subject_name',
        'roomid': 'room_id',
        'classroomid': 'room_id',
        'roomnumber': 'room_number',
        'classroomnumber': 'room_number',
        'roomname': 'room_name',
        'classroomname': 'room_name',
        'roomtype': 'room_type',
        'programid': 'program_id',
        'programname': 'program_name',
        'slotid': 'slot_id',
        'starttime': 'start_time',
        'endtime': 'end_time',
        'maxhoursperweek': 'max_hours_per_week',
        'theoryhours': 'theory_hours',
        'labhours': 'lab_hours',
        'tutorialhours': 'tutorial_hours',
        'hoursperweek': 'hours_per_week',
        'experienceyears': 'experience_years',
        'studentcount': 'strength',
        'strength': 'strength',
        'hasprojector': 'has_projector',
        'hassmartboard': 'has_smart_board',
        'hasac': 'has_ac',
        'isavailable': 'available',
    }
    DATASET_REQUIRED_COLUMNS = {
        'batches': [('batch_id',), ('department',), ('semester',), ('section',), ('batch',)],
        'classrooms': [('room_id',), ('room_number', 'room_name'), ('room_type',), ('capacity',)],
        'faculty': [('faculty_id',), ('faculty_name',), ('department',)],
        'faculty_availability': [('faculty_id',), ('day',), ('start_time',), ('end_time',), ('status',)],
        'faculty_subject': [('faculty_id',), ('subject_code',)],
        'programs': [('program_id',), ('department',), ('program_name',)],
        'room_availability': [('room_id',), ('day',), ('start_time',), ('end_time',), ('status',)],
        'sections': [('section_id',), ('department',), ('semester',), ('section',), ('strength',)],
        'semester_subjects': [('semester',), ('subject_code',)],
        'subjects': [('subject_code',), ('subject_name',), ('semester',), ('department',), ('credits',)],
        'timetable_slots': [('slot_id',), ('start_time',), ('end_time',), ('duration',), ('type',)],
    }
    DATASET_PRIMARY_KEYS = {
        'batches': ('batch_id',),
        'classrooms': ('room_id',),
        'faculty': ('faculty_id',),
        'programs': ('program_id',),
        'sections': ('section_id',),
        'subjects': ('subject_code',),
        'timetable_slots': ('slot_id',),
    }
    DATASET_INTEGER_FIELDS = {
        'capacity',
        'duration',
        'floor',
        'hours_per_week',
        'max_hours_per_week',
        'slot_order',
        'strength',
        'theory_hours',
        'tutorial_hours',
    }
    DATASET_DECIMAL_FIELDS = {'credits', 'experience_years'}
    DATASET_TIME_FIELDS = {'start_time', 'end_time'}
    DATASET_BOOLEAN_FIELDS = {'available', 'has_ac', 'has_projector', 'has_smart_board', 'mandatory'}
    DATASET_DISPLAY_COLUMNS = {
        'batch_id': 'Batch_ID',
        'faculty_id': 'Faculty_ID',
        'subject_code': 'Subject_Code',
        'room_id': 'Room_ID',
        'section_id': 'Section_ID',
        'program_id': 'Program_ID',
        'lab_hours': 'Lab_Hours',
    }
    REQUIRED_COLUMNS = [
        'department',
        'semester',
        'section',
        'teacher',
        'subject',
        'room',
        'day',
        'start_time',
        'end_time',
    ]
    COMBINED_DATASET_COLUMNS = [
        'teacher_name',
        'subject_name',
        'weekly_hours',
        'department',
        'semester',
        'section',
        'classroom_name',
        'teacher_email',
        'room_type',
    ]
    PLACEHOLDERS = {
        'department': 'CSE',
        'semester': '3',
        'section': 'A',
        'teacher': 'Faculty',
        'room': '101',
    }
    IGNORED_CELL_TERMS = {'', 'lunch', 'break', 'short break', 'lunch break', 'recess'}
    DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
    DAY_ALIASES = {
        'mon': 'Monday',
        'monday': 'Monday',
        'tue': 'Tuesday',
        'tues': 'Tuesday',
        'tuesday': 'Tuesday',
        'wed': 'Wednesday',
        'wednesday': 'Wednesday',
        'thu': 'Thursday',
        'thur': 'Thursday',
        'thurs': 'Thursday',
        'thursday': 'Thursday',
        'fri': 'Friday',
        'friday': 'Friday',
        'sat': 'Saturday',
        'saturday': 'Saturday',
    }
    COLUMN_ALIASES = {
        'department_name': 'department',
        'dept': 'department',
        'dept_name': 'department',
        'semester_number': 'semester',
        'sem': 'semester',
        'semester_name': 'semester',
        'term': 'semester',
        'class': 'section',
        'class_section': 'section',
        'section_name': 'section',
        'assigned_section': 'section',
        'teacher_name': 'teacher',
        'faculty_id': 'faculty_id',
        'teacher_id': 'faculty_id',
        'faculty': 'teacher',
        'faculty_name': 'teacher',
        'staff_name': 'teacher',
        'subject_name': 'subject',
        'subject_code': 'code',
        'course': 'subject',
        'course_name': 'subject',
        'classroom': 'room',
        'classroom_name': 'room',
        'room_name': 'room',
        'room_type': 'room_type',
        'classroom_type': 'room_type',
        'type': 'room_type',
        'day_of_week': 'day',
        'dayname': 'day',
        'time_slot': 'time_slot',
        'timeslot': 'time_slot',
        'start': 'start_time',
        'end': 'end_time',
        'start_time': 'start_time',
        'end_time': 'end_time',
        'teacher_email': 'teacher_email',
        'faculty_email': 'teacher_email',
        'college_email': 'teacher_email',
        'email': 'teacher_email',
        'weekly_hours': 'hours_per_week',
        'weekly_workload': 'hours_per_week',
        'workload': 'hours_per_week',
        'hours_per_week': 'hours_per_week',
        'hours_week': 'hours_per_week',
        'credits': 'credits',
        'credit': 'credits',
        'hours': 'hours_per_week',
        'lab': 'requires_lab',
        'has_lab': 'requires_lab',
        'requires_lab': 'requires_lab',
        'practical': 'requires_lab',
        'theory_lab': 'requires_lab',
        'theorylab': 'requires_lab',
        'type_theory_lab': 'requires_lab',
        'subject_type': 'requires_lab',
        'lab_hours': 'lab_hours',
        'theory_hours': 'theory_hours',
        'tutorial_hours': 'tutorial_hours',
        'tutorial': 'tutorial_hours',
        'batch': 'batch',
        'student_batch': 'batch',
        'lab_batch': 'batch',
        'room_number': 'room_number',
        'room_id': 'room_id',
        'capacity': 'capacity',
        'slot_order': 'slot_order',
        'starttime': 'start_time',
        'endtime': 'end_time',
    }
    RESOURCE_SHEET_HINTS = {
        'teachers': ('teacher', 'faculty', 'staff', 'employee'),
        'subjects': ('subject', 'course', 'module'),
        'departments': ('department', 'dept'),
        'sections': ('section', 'division', 'batch'),
        'rooms': ('room', 'classroom', 'lab', 'hall'),
        'time_slots': ('time', 'slot', 'period'),
        'labs': ('lab', 'laboratory', 'practical'),
    }

    @classmethod
    def _load_workbook(cls, workbook_path: str):
        extension = os.path.splitext(workbook_path)[1].lower()
        if extension == '.xls':
            try:
                import xlrd
            except ImportError as exc:
                raise ExcelParseError('Legacy .xls support is unavailable. Install the backend Excel dependencies and retry.') from exc

            try:
                source = xlrd.open_workbook(workbook_path)
            except (OSError, xlrd.biffh.XLRDError, ValueError) as exc:
                raise ExcelParseError('The uploaded .xls file is invalid or corrupted.') from exc

            workbook = Workbook()
            workbook.remove(workbook.active)
            for source_sheet in source.sheets():
                worksheet = workbook.create_sheet(source_sheet.name)
                worksheet.sheet_state = 'hidden' if getattr(source_sheet, 'visibility', 0) else 'visible'
                for row_index in range(source_sheet.nrows):
                    for column_index in range(source_sheet.ncols):
                        cell = source_sheet.cell(row_index, column_index)
                        if cell.ctype in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
                            value = None
                        elif cell.ctype == xlrd.XL_CELL_DATE:
                            value = xlrd.xldate.xldate_as_datetime(cell.value, source.datemode)
                        elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                            value = bool(cell.value)
                        elif cell.ctype == xlrd.XL_CELL_ERROR:
                            value = f'Excel error {cell.value}'
                        else:
                            value = cell.value
                        worksheet.cell(row_index + 1, column_index + 1, value)
                for min_row, max_row, min_column, max_column in source_sheet.merged_cells:
                    worksheet.merge_cells(
                        start_row=min_row + 1,
                        start_column=min_column + 1,
                        end_row=max_row,
                        end_column=max_column,
                    )
            source.release_resources()
            return workbook

        try:
            return load_workbook(workbook_path, data_only=True, read_only=False)
        except (BadZipFile, InvalidFileException, OSError, ValueError) as exc:
            raise ExcelParseError('The uploaded Excel file is invalid or corrupted.') from exc

    @classmethod
    def excel_to_csv_text(cls, workbook_path: str, selected_sheets: Optional[List[str]] = None) -> str:
        parsed = cls.parse_workbook(workbook_path, selected_sheets=selected_sheets)
        if parsed.get('errors'):
            raise ExcelParseError(parsed['message'])
        if parsed.get('schedule_rows'):
            return cls._to_csv(parsed['schedule_rows'])
        if parsed.get('schedule_plan', {}).get('sessions'):
            return cls._to_csv(parsed['schedule_plan']['sessions'])
        raise ExcelParseError(parsed['message'])

    @classmethod
    def parse_workbook(cls, workbook_path: str, selected_sheets: Optional[List[str]] = None) -> Dict[str, object]:
        workbook = cls._load_workbook(workbook_path)
        selected_sheet_names = cls._normalize_selected_sheets(selected_sheets)
        parsed: Dict[str, object] = {
            'teachers': [],
            'subjects': [],
            'departments': [],
            'sections': [],
            'rooms': [],
            'time_slots': [],
            'teacher_subject_mappings': [],
            'schedule_rows': [],
            'warnings': [],
            'errors': [],
            'sheets': [],
            'message': 'Workbook processed successfully.',
        }

        for worksheet in workbook.worksheets:
            if getattr(worksheet, 'sheet_state', 'visible') == 'hidden':
                continue
            if selected_sheet_names is not None and not cls._should_include_sheet(worksheet.title, selected_sheet_names):
                continue
            rows = cls._sheet_values(worksheet)
            if not rows:
                continue
            parsed['sheets'].append({'name': worksheet.title, 'row_count': len(rows)})
            sheet_kind = cls._detect_sheet_kind(rows, worksheet.title)
            if sheet_kind == 'unknown':
                sheet_kind = cls._infer_sheet_kind(rows)

            if cls._is_teacher_subject_mapping_sheet(rows, worksheet.title):
                parsed['teacher_subject_mappings'].extend(cls._extract_teacher_subject_mappings(rows))
            elif sheet_kind == 'teachers':
                parsed['teachers'].extend(cls._extract_teacher_rows(rows))
            elif sheet_kind == 'subjects':
                parsed['subjects'].extend(cls._extract_subject_rows(rows))
            elif sheet_kind == 'departments':
                parsed['departments'].extend(cls._extract_department_rows(rows))
            elif sheet_kind == 'sections':
                parsed['sections'].extend(cls._extract_section_rows(rows))
            elif sheet_kind == 'rooms':
                parsed['rooms'].extend(cls._extract_room_rows(rows))
            elif sheet_kind == 'time_slots':
                parsed['time_slots'].extend(cls._extract_time_slot_rows(rows))
            elif sheet_kind == 'labs':
                parsed['rooms'].extend(cls._extract_room_rows(rows, room_type='lab'))
            elif sheet_kind == 'schedule':
                extracted = cls._extract_schedule_rows(rows)
                if not extracted:
                    from csv_handler.universal_converter import UniversalDatasetConverter
                    extracted = UniversalDatasetConverter.try_parse_college_grid_rows(rows)
                parsed['schedule_rows'].extend(extracted)
            else:
                from csv_handler.universal_converter import UniversalDatasetConverter
                grid_rows = UniversalDatasetConverter.try_parse_college_grid_rows(rows)
                if grid_rows:
                    parsed['schedule_rows'].extend(grid_rows)

        if parsed.get('schedule_rows') and not parsed.get('subjects') and not parsed.get('sections') and not parsed.get('teachers') and not parsed.get('rooms') and not parsed.get('time_slots'):
            parsed['schedule_plan'] = {
                'sessions': parsed['schedule_rows'],
                'errors': [],
                'warnings': [],
                'summary': {'total_sessions': len(parsed['schedule_rows'])},
            }
            parsed['message'] = f"Successfully detected {len(parsed['sheets'])} worksheet(s) and imported {len(parsed['schedule_rows'])} timetable assignment(s)."
            workbook.close()
            return parsed
        return cls._finish_parse_workbook(parsed, workbook)

    @classmethod
    def parse_relational_workbook(cls, workbook_path: str, selected_sheets: Optional[List[str]] = None) -> Dict[str, object]:
            workbook = cls._load_workbook(workbook_path)
            selected_sheet_names = cls._normalize_selected_sheets(selected_sheets)
            parsed: Dict[str, object] = {
                'is_relational_workbook': False,
                'sheets': [],
                'data': {},
                'errors': [],
                'worksheet_counts': [],
            }
            seen_primary_keys = {}

            try:
                for worksheet in workbook.worksheets:
                    if getattr(worksheet, 'sheet_state', 'visible') == 'hidden':
                        continue
                    if selected_sheet_names is not None and not cls._should_include_sheet(worksheet.title, selected_sheet_names):
                        continue

                    rows = cls._typed_sheet_values(worksheet)
                    nonempty_rows = [
                        (row_number, row)
                        for row_number, row in enumerate(rows, start=1)
                        if any(value is not None and str(value).strip() for value in row)
                    ]
                    if not nonempty_rows:
                        continue

                    canonical_sheet = cls._dataset_sheet_key(worksheet.title)
                    sheet_info = {
                        'name': worksheet.title,
                        'key': canonical_sheet,
                        'row_count': 0,
                        'records': [],
                    }
                    parsed['sheets'].append(sheet_info)
                    if canonical_sheet is None:
                        parsed['worksheet_counts'].append({
                            'name': worksheet.title,
                            'record_count': max(0, len(nonempty_rows) - 1),
                        })
                        continue

                    header_index, header_map, source_headers = cls._find_dataset_header(
                        nonempty_rows,
                        cls.DATASET_REQUIRED_COLUMNS[canonical_sheet],
                    )
                    missing_groups = [
                        group for group in cls.DATASET_REQUIRED_COLUMNS[canonical_sheet]
                        if not any(candidate in header_map for candidate in group)
                    ]
                    for group in missing_groups:
                        missing_column = cls.DATASET_DISPLAY_COLUMNS.get(group[0], cls._dataset_display_column(group[0]))
                        parsed['errors'].append(cls._dataset_error(
                            worksheet.title,
                            None,
                            missing_column,
                            None,
                            f'Missing required column {missing_column} in {worksheet.title} worksheet.',
                        ))
                    if missing_groups:
                        parsed['worksheet_counts'].append({'name': worksheet.title, 'record_count': 0})
                        continue

                    seen_keys = seen_primary_keys.setdefault(canonical_sheet, set())
                    records = []
                    for excel_row_number, row in nonempty_rows:
                        if excel_row_number <= header_index:
                            continue

                        raw_values = {}
                        values = {}
                        for canonical_column, column_index in header_map.items():
                            if column_index >= len(row):
                                continue
                            raw_value = row[column_index]
                            source_header = source_headers[column_index]
                            raw_values[source_header] = cls._json_safe_value(raw_value)
                            normalized, error_message = cls._normalize_dataset_value(
                                canonical_sheet,
                                canonical_column,
                                raw_value,
                            )
                            if error_message:
                                parsed['errors'].append(cls._dataset_error(
                                    worksheet.title,
                                    excel_row_number,
                                    source_header,
                                    raw_value,
                                    f'Invalid data type in {worksheet.title} worksheet, row {excel_row_number}, column {source_header}: {error_message}',
                                ))
                            values[canonical_column] = normalized

                        for group in cls.DATASET_REQUIRED_COLUMNS[canonical_sheet]:
                            required_field = next((candidate for candidate in group if candidate in header_map), group[0])
                            value = values.get(required_field)
                            if value is None or value == '':
                                column_index = header_map.get(required_field)
                                source_header = source_headers[column_index] if column_index is not None else cls._dataset_display_column(required_field)
                                parsed['errors'].append(cls._dataset_error(
                                    worksheet.title,
                                    excel_row_number,
                                    source_header,
                                    None,
                                    f'Missing required value in {worksheet.title} worksheet, row {excel_row_number}, column {source_header}.',
                                ))

                        if (
                            canonical_sheet in {'faculty_availability', 'room_availability', 'timetable_slots'}
                            and values.get('start_time')
                            and values.get('end_time')
                            and values['start_time'] >= values['end_time']
                        ):
                            parsed['errors'].append(cls._dataset_error(
                                worksheet.title,
                                excel_row_number,
                                'End_Time',
                                values['end_time'],
                                f'End_Time must be later than Start_Time in {worksheet.title} worksheet, row {excel_row_number}.',
                            ))

                        duplicate_fields = cls.DATASET_PRIMARY_KEYS.get(canonical_sheet, ())
                        if duplicate_fields and all(values.get(field) not in (None, '') for field in duplicate_fields):
                            duplicate_key = tuple(str(values[field]).strip().casefold() for field in duplicate_fields)
                            if duplicate_key in seen_keys:
                                display = ', '.join(cls._dataset_display_column(field) for field in duplicate_fields)
                                parsed['errors'].append(cls._dataset_error(
                                    worksheet.title,
                                    excel_row_number,
                                    display,
                                    ', '.join(str(values[field]) for field in duplicate_fields),
                                    f'Duplicate {display} found in {worksheet.title} worksheet, row {excel_row_number}.',
                                ))
                            seen_keys.add(duplicate_key)

                        records.append({
                            'sheet_name': worksheet.title,
                            'row_number': excel_row_number,
                            'values': values,
                            'raw_values': raw_values,
                        })

                    sheet_info['records'] = records
                    sheet_info['row_count'] = len(records)
                    parsed['data'].setdefault(canonical_sheet, []).extend(records)
                    parsed['worksheet_counts'].append({
                        'name': worksheet.title,
                        'record_count': len(records),
                    })

                present_sheets = set(parsed['data'])
                parsed['is_relational_workbook'] = bool(
                    'programs' in present_sheets
                    or (
                        {'faculty', 'subjects', 'sections'} <= present_sheets
                        and bool(present_sheets.intersection({
                            'faculty_subject',
                            'faculty_availability',
                            'room_availability',
                            'semester_subjects',
                            'timetable_slots',
                        }))
                    )
                )
                if parsed['is_relational_workbook']:
                    cls._validate_dataset_references(parsed)
            finally:
                workbook.close()
                gc.collect()

            return parsed

    @classmethod
    def _dataset_sheet_key(cls, sheet_name: str) -> Optional[str]:
            normalized = re.sub(r'[^a-z0-9]+', '_', str(sheet_name).strip().lower()).strip('_')
            return cls.DATASET_SHEET_ALIASES.get(normalized)

    @classmethod
    def _find_dataset_header(cls, nonempty_rows, required_groups):
            best_row = nonempty_rows[0][0]
            best_headers = []
            best_map = {}
            best_score = -1

            for row_number, row in nonempty_rows[:20]:
                headers = [str(value).strip() if value is not None else '' for value in row]
                header_map = {}
                for column_index, header in enumerate(headers):
                    normalized = re.sub(r'[^a-z0-9]+', '', header.lower())
                    canonical = cls.DATASET_COLUMN_ALIASES.get(
                        normalized,
                        re.sub(r'[^a-z0-9]+', '_', header.lower()).strip('_'),
                    )
                    if canonical and canonical not in header_map:
                        header_map[canonical] = column_index
                score = sum(any(candidate in header_map for candidate in group) for group in required_groups)
                if score > best_score:
                    best_row, best_headers, best_map, best_score = row_number, headers, header_map, score
                if score == len(required_groups):
                    return row_number, header_map, headers

            return best_row, best_map, best_headers

    @classmethod
    def _normalize_dataset_value(cls, sheet_key: str, field: str, value):
            if value is None or (isinstance(value, str) and not value.strip()):
                return None, None
            if isinstance(value, float) and math.isnan(value):
                return None, None
            if field in cls.DATASET_TIME_FIELDS:
                try:
                    return cls._normalize_workbook_time(value), None
                except (TypeError, ValueError, OverflowError) as exc:
                    return None, f'expected a valid time such as HH:MM; received {value!r} ({exc})'
            if field == 'semester':
                if isinstance(value, bool):
                    return None, f'expected a semester number; received {value!r}'
                text = str(value).strip()
                match = re.fullmatch(r'(?i)(?:semester|sem)\s*(\d+(?:\.0+)?)', text)
                if match:
                    text = match.group(1)
                try:
                    number = float(text)
                except (TypeError, ValueError):
                    return None, f'expected a semester number; received {value!r}'
                if not number.is_integer():
                    return None, f'expected a whole semester number; received {value!r}'
                return str(int(number)), None
            if field == 'lab_hours':
                parsed_number, error = cls._normalize_number(value, allow_decimal=True)
                if error:
                    if isinstance(value, str) and re.fullmatch(r'\s*\d+(?:\.\d+)?\s*\*\s*', value):
                        return value.strip(), None
                    return None, error
                return parsed_number, None
            if field in cls.DATASET_INTEGER_FIELDS and not (
                field == 'duration' and sheet_key == 'programs'
            ):
                return cls._normalize_number(value, allow_decimal=False)
            if field in cls.DATASET_DECIMAL_FIELDS:
                return cls._normalize_number(value, allow_decimal=True)
            if field in cls.DATASET_BOOLEAN_FIELDS:
                if isinstance(value, bool):
                    return value, None
                normalized = str(value).strip().lower()
                if normalized in {'true', 'yes', 'y', '1'}:
                    return True, None
                if normalized in {'false', 'no', 'n', '0'}:
                    return False, None
                return None, f'expected TRUE/FALSE or Yes/No; received {value!r}'
            if field == 'day':
                day_aliases = {
                    'mon': 'Monday', 'monday': 'Monday',
                    'tue': 'Tuesday', 'tues': 'Tuesday', 'tuesday': 'Tuesday',
                    'wed': 'Wednesday', 'wednesday': 'Wednesday',
                    'thu': 'Thursday', 'thur': 'Thursday', 'thurs': 'Thursday', 'thursday': 'Thursday',
                    'fri': 'Friday', 'friday': 'Friday',
                    'sat': 'Saturday', 'saturday': 'Saturday',
                    'sun': 'Sunday', 'sunday': 'Sunday',
                }
                day = day_aliases.get(str(value).strip().lower())
                if not day:
                    return None, f'expected a weekday name; received {value!r}'
                return day, None
            if field == 'status' and sheet_key in {'faculty_availability', 'room_availability'}:
                status = str(value).strip().lower()
                if status in {'available', 'true', 'yes', 'y', '1'}:
                    return 'available', None
                if status in {'unavailable', 'false', 'no', 'n', '0'}:
                    return 'unavailable', None
                return None, f'expected Available or Unavailable; received {value!r}'
            if field == 'email':
                email = str(value).strip()
                if not re.fullmatch(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
                    return None, f'expected a valid email address; received {value!r}'
                return email.lower(), None
            if isinstance(value, (datetime, time)):
                return cls._json_safe_value(value), None
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if float(value).is_integer():
                    value = int(value)
            return re.sub(r'\s+', ' ', str(value)).strip(), None

    @staticmethod
    def _normalize_number(value, allow_decimal):
            if isinstance(value, bool):
                return None, f'expected a numeric value; received {value!r}'
            try:
                number = float(str(value).strip())
            except (TypeError, ValueError):
                return None, f'expected a numeric value; received {value!r}'
            if number != number or number in (float('inf'), float('-inf')):
                return None, f'expected a finite numeric value; received {value!r}'
            if number.is_integer():
                return int(number), None
            if allow_decimal:
                return number, None
            return None, f'expected a whole number; received {value!r}'

    @staticmethod
    def _normalize_workbook_time(value):
            if isinstance(value, datetime):
                return value.strftime('%H:%M')
            if isinstance(value, time):
                return value.strftime('%H:%M')
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if 0 <= float(value) < 1:
                    total_minutes = round(float(value) * 24 * 60) % (24 * 60)
                    return f'{total_minutes // 60:02d}:{total_minutes % 60:02d}'
                if float(value).is_integer() and 0 <= int(value) <= 23:
                    return f'{int(value):02d}:00'
                raise ValueError('numeric Excel time is outside the supported range')
            text = str(value).strip()
            for pattern in ('%H:%M', '%H:%M:%S', '%I:%M %p', '%I:%M:%S %p'):
                try:
                    return datetime.strptime(text, pattern).strftime('%H:%M')
                except ValueError:
                    continue
            raise ValueError('unrecognized time')

    @staticmethod
    def _json_safe_value(value):
            if isinstance(value, (datetime, time)):
                return value.isoformat()
            if isinstance(value, (str, int, float, bool)) or value is None:
                return value
            return str(value)

    @staticmethod
    def _dataset_display_column(field: str) -> str:
            return '_'.join(part.capitalize() for part in field.split('_'))

    @staticmethod
    def _dataset_error(sheet, row, column, value, message, suggestion=None):
            error = {
                'sheet': sheet,
                'row': row,
                'column': column,
                'value': ExcelTableParser._json_safe_value(value),
                'message': message,
            }
            if suggestion:
                error['suggestion'] = suggestion
            return error

    @staticmethod
    def _reference_key(value):
            if value is None:
                return ''
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if math.isfinite(float(value)) and float(value).is_integer():
                    value = int(value)
            return re.sub(r'\s+', ' ', str(value)).strip().casefold()

    @classmethod
    def _reference_suggestion(cls, value, candidates, display_column):
            candidate_values = {
                cls._reference_key(candidate): str(candidate).strip()
                for candidate in candidates
                if candidate not in (None, '')
            }
            key = cls._reference_key(value)
            matches = get_close_matches(key, list(candidate_values), n=2, cutoff=0.82)
            if len(matches) == 1:
                return (
                    f"Verify whether '{candidate_values[matches[0]]}' is the intended "
                    f"{display_column}; no automatic remapping was made."
                )
            return (
                f"Use a verified {display_column} from the referenced worksheet; "
                'no automatic remapping was made.'
            )

    @classmethod
    def _validate_dataset_references(cls, parsed):
            data = parsed['data']
            def reference_values(records, field):
                return {
                    cls._reference_key(record['values'].get(field)): record['values'].get(field)
                    for record in records
                    if record['values'].get(field) not in (None, '')
                }

            faculty_ids = reference_values(data.get('faculty', []), 'faculty_id')
            subject_codes = reference_values(data.get('subjects', []), 'subject_code')
            room_ids = reference_values(data.get('classrooms', []), 'room_id')
            section_ids = reference_values(data.get('sections', []), 'section_id')
            batch_ids = reference_values(data.get('batches', []), 'batch_id')
            batch_codes = reference_values(data.get('batches', []), 'batch')
            program_ids = reference_values(data.get('programs', []), 'program_id')
            section_keys = {
                (
                    cls._reference_key(record['values'].get('department')),
                    cls._reference_key(record['values'].get('semester')),
                    cls._reference_key(record['values'].get('section')),
                )
                for record in data.get('sections', [])
            }
            checks = (
                ('faculty_subject', 'faculty_id', faculty_ids, 'Faculty_ID'),
                ('faculty_subject', 'subject_code', subject_codes, 'Subject_Code'),
                ('faculty_availability', 'faculty_id', faculty_ids, 'Faculty_ID'),
                ('room_availability', 'room_id', room_ids, 'Room_ID'),
                ('semester_subjects', 'subject_code', subject_codes, 'Subject_Code'),
                ('batches', 'section', section_keys, 'Section'),
            )
            for sheet_key, field, valid_values, display_column in checks:
                for record in data.get(sheet_key, []):
                    value = record['values'].get(field)
                    if value in (None, ''):
                        continue
                    if field == 'section' and sheet_key == 'batches':
                        section_key = (
                            cls._reference_key(record['values'].get('department')),
                            cls._reference_key(record['values'].get('semester')),
                            cls._reference_key(value),
                        )
                        is_valid = section_key in valid_values
                    else:
                        is_valid = cls._reference_key(value) in valid_values
                    if not is_valid:
                        actual_sheet = record.get('sheet_name', sheet_key)
                        row_number = record['row_number']
                        message = (
                            f'Unknown {display_column} {value} in {actual_sheet} worksheet, row {row_number}.'
                        )
                        if field == 'subject_code' and sheet_key == 'faculty_subject':
                            suggestion = (
                                'Add this subject to the subjects worksheet if it is valid, or map this cell '
                                'to a verified Subject_Code already listed there. No safe mapping was found; '
                                'the value was not changed.'
                            )
                        elif field == 'section' and sheet_key == 'batches':
                            suggestion = cls._reference_suggestion(
                                value,
                                (
                                    section['values'].get('section')
                                    for section in data.get('sections', [])
                                ),
                                display_column,
                            )
                        else:
                            suggestion = cls._reference_suggestion(value, valid_values.values(), display_column)
                        parsed['errors'].append(cls._dataset_error(
                            actual_sheet,
                            row_number,
                            display_column,
                            value,
                            message,
                            suggestion,
                        ))

            for sheet_key, records in data.items():
                for record in records:
                    for field, valid_values, display_column in (
                        ('faculty_id', faculty_ids, 'Faculty_ID'),
                        ('subject_code', subject_codes, 'Subject_Code'),
                        ('room_id', room_ids, 'Room_ID'),
                        ('section_id', section_ids, 'Section_ID'),
                        ('batch_id', batch_ids, 'Batch_ID'),
                        ('program_id', program_ids, 'Program_ID'),
                    ):
                        if field not in record['values'] or sheet_key == {
                            'faculty_id': 'faculty',
                            'subject_code': 'subjects',
                            'room_id': 'classrooms',
                            'section_id': 'sections',
                            'batch_id': 'batches',
                            'program_id': 'programs',
                        }[field]:
                            continue
                        if (sheet_key, field) in {
                            ('faculty_subject', 'faculty_id'),
                            ('faculty_subject', 'subject_code'),
                            ('faculty_availability', 'faculty_id'),
                            ('room_availability', 'room_id'),
                            ('semester_subjects', 'subject_code'),
                        }:
                            continue
                        value = record['values'].get(field)
                        if value in (None, '') or cls._reference_key(value) in valid_values:
                            continue
                        actual_sheet = record.get('sheet_name', sheet_key)
                        parsed['errors'].append(cls._dataset_error(
                            actual_sheet,
                            record['row_number'],
                            display_column,
                            value,
                            f'Unknown {display_column} {value} in {actual_sheet} worksheet, row {record["row_number"]}.',
                            cls._reference_suggestion(value, valid_values.values(), display_column),
                        ))

                    batch_value = record['values'].get('batch')
                    if sheet_key != 'batches' and batch_value not in (None, ''):
                        if cls._reference_key(batch_value) not in batch_codes:
                            actual_sheet = record.get('sheet_name', sheet_key)
                            parsed['errors'].append(cls._dataset_error(
                                actual_sheet,
                                record['row_number'],
                                'Batch',
                                batch_value,
                                f'Unknown Batch {batch_value} in {actual_sheet} worksheet, row {record["row_number"]}.',
                                cls._reference_suggestion(batch_value, batch_codes.values(), 'Batch'),
                            ))

    @classmethod
    def _finish_parse_workbook(cls, parsed: Dict[str, object], workbook) -> Dict[str, object]:
        if not parsed['teachers'] and not parsed['subjects'] and not parsed['departments'] and not parsed['sections'] and not parsed['rooms'] and not parsed['time_slots'] and not parsed['schedule_rows']:
            if workbook.worksheets:
                missing_sheet = workbook.worksheets[0].title
                parsed['errors'].append(f"Sheet '{missing_sheet}' does not contain the required timetable columns (department, semester, section, teacher, subject, room, day, start_time, end_time).")
                parsed['message'] = f"Sheet '{missing_sheet}' does not contain the required timetable columns (department, semester, section, teacher, subject, room, day, start_time, end_time)."
            else:
                parsed['errors'].append('No recognizable timetable data was found in the workbook.')
                parsed['message'] = 'No recognizable timetable data was found. Add sheets with teachers, subjects, departments, sections, rooms, time slots, or timetable assignments.'
            workbook.close()
            return parsed

        cls._apply_relationship_data(parsed)
        cls._seed_missing_data_from_schedule_rows(parsed)

        if not parsed['departments']:
            parsed['departments'].append({'name': 'CSE', 'code': 'CSE'})
        if not parsed['sections']:
            parsed['sections'].append({'name': 'A', 'semester': '3', 'department': parsed['departments'][0]['name']})
        if not parsed['time_slots']:
            parsed['time_slots'] = cls._default_time_slots()
        if not parsed['rooms']:
            if any(str(subject.get('requires_lab') or '').lower() in {'true', '1', 'yes', 'lab', 'practical'} for subject in parsed['subjects']):
                parsed['rooms'].append({'room_number': 'Lab101', 'capacity': 30, 'room_type': 'lab'})
            parsed['rooms'].append({'room_number': '101', 'capacity': 60, 'room_type': 'lecture'})

        schedule_plan = cls.build_schedule_plan(parsed)
        parsed['schedule_plan'] = schedule_plan
        if schedule_plan.get('errors'):
            parsed['errors'].extend(schedule_plan['errors'])
        if schedule_plan.get('warnings'):
            parsed['warnings'].extend(schedule_plan['warnings'])
        if parsed['errors']:
            parsed['message'] = 'Workbook was processed with validation issues: ' + '; '.join(parsed['errors'])
        else:
            parsed['message'] = f"Successfully detected {len(parsed['sheets'])} worksheet(s) and generated {schedule_plan['summary']['total_sessions']} timetable session(s)."
        workbook.close()
        return parsed

    @staticmethod
    def _normalize_selected_sheets(selected_sheets: Optional[List[str]]) -> Optional[set]:
        if selected_sheets is None:
            return None
        normalized_sheets = {
            re.sub(r'[^a-z0-9]+', '_', str(sheet).strip().lower()).strip('_')
            for sheet in selected_sheets
            if str(sheet).strip()
        }
        return normalized_sheets

    @classmethod
    def _should_include_sheet(cls, sheet_name: str, selected_sheets: set) -> bool:
        normalized_sheet_name = re.sub(r'[^a-z0-9]+', '_', str(sheet_name).strip().lower()).strip('_')
        return not selected_sheets or normalized_sheet_name in selected_sheets

    @classmethod
    def _seed_missing_data_from_schedule_rows(cls, parsed: Dict[str, object]) -> None:
        schedule_rows = parsed.get('schedule_rows', [])
        if not schedule_rows:
            return

        if not parsed.get('subjects'):
            by_subject: Dict[str, Dict[str, str]] = {}
            for row in schedule_rows:
                code = (row.get('subject_code') or row.get('subject') or '').strip()
                name = (row.get('subject_name') or row.get('subject') or code or 'Subject').strip()
                if not code and not name:
                    continue
                key = (code or name).lower()
                if key not in by_subject:
                    by_subject[key] = {
                        'code': code or name,
                        'name': name or code,
                        'department': row.get('department') or 'CSE',
                        'semester': cls._normalize_semester(row.get('semester') or ''),
                        'hours_per_week': '1',
                        'requires_lab': 'false',
                        'teacher': row.get('teacher') or '',
                    }
                else:
                    by_subject[key]['teacher'] = by_subject[key].get('teacher') or row.get('teacher') or ''
                    by_subject[key]['department'] = by_subject[key].get('department') or row.get('department') or 'CSE'
            parsed['subjects'] = list(by_subject.values())

        if not parsed.get('sections'):
            by_section: Dict[str, Dict[str, str]] = {}
            for row in schedule_rows:
                section_name = (row.get('section') or '').strip()
                if not section_name:
                    continue
                dept = (row.get('department') or 'CSE').strip()
                semester = cls._normalize_semester(row.get('semester') or '3')
                key = (dept.lower(), semester, section_name.lower())
                if key not in by_section:
                    by_section[key] = {'name': section_name, 'department': dept, 'semester': semester}
            parsed['sections'] = list(by_section.values())

        if not parsed.get('teachers'):
            seen = set()
            teachers = []
            for row in schedule_rows:
                teacher_name = (row.get('teacher') or '').strip()
                if not teacher_name or teacher_name.lower() in seen:
                    continue
                seen.add(teacher_name.lower())
                teachers.append({'name': teacher_name, 'department': row.get('department') or 'CSE', 'email': ''})
            parsed['teachers'] = teachers

    @classmethod
    def build_schedule_plan(cls, parsed: Dict[str, object]) -> Dict[str, object]:
        departments = parsed.get('departments', []) or []
        sections = parsed.get('sections', []) or []
        subjects = parsed.get('subjects', []) or []
        teachers = parsed.get('teachers', []) or []
        rooms = parsed.get('rooms', []) or []
        time_slots = parsed.get('time_slots', []) or []
        errors: List[str] = []
        warnings: List[str] = []

        if not sections:
            errors.append('No section data available for timetable generation.')
        if not subjects:
            errors.append('No subject data available for timetable generation.')
        if not teachers:
            warnings.append('No teacher data available; placeholder faculty names will be used.')
        if not rooms:
            errors.append('No classroom data available for timetable generation.')
        if not time_slots:
            warnings.append('No time slots were detected; using default time slots.')
            time_slots = cls._default_time_slots()

        if errors:
            return {'sessions': [], 'errors': errors, 'warnings': warnings, 'summary': {'total_sessions': 0}}

        sessions: List[Dict[str, str]] = []
        teacher_pool = [teacher for teacher in teachers if teacher.get('name')]
        lecture_rooms = [room for room in rooms if str(room.get('room_type', 'lecture')).lower() != 'lab']
        lab_rooms = [room for room in rooms if str(room.get('room_type', 'lecture')).lower() == 'lab']
        ordered_time_slots = sorted(
            time_slots, key=lambda slot: cls._safe_int(slot.get('slot_order'), default=time_slots.index(slot))
        )
        consecutive_pairs = cls._consecutive_slot_pairs(ordered_time_slots)
        days = cls.DAYS
        occupied_slots = set()
        session_index = 0

        for section_index, section in enumerate(sections):
            section_name = section.get('name') or 'A'
            section_department = section.get('department') or (departments[0].get('name') if departments else 'CSE')
            section_batch = section.get('batch') or ''
            for subject_index, subject in enumerate(subjects):
                subject_department = subject.get('department') or section_department
                if subject_department and section_department.lower() != subject_department.lower():
                    continue
                subject_semester = subject.get('semester') or cls._infer_subject_semester(subject)
                section_semester = str(section.get('semester') or '').strip()
                if subject_semester and section_semester and str(subject_semester).strip() != section_semester:
                    continue
                teacher_name = subject.get('teacher') or (
                    teacher_pool[(section_index + subject_index) % len(teacher_pool)].get('name')
                    if teacher_pool else cls.PLACEHOLDERS['teacher']
                )
                subject_code = subject.get('code') or ''
                subject_name = subject.get('name') or subject_code or 'Subject'
                subject_display = cls._combine_subject_display(subject_code, subject_name)
                batch = subject.get('batch') or section_batch
                is_lab = str(subject.get('requires_lab') or '').lower() in {'true', '1', 'yes', 'lab', 'practical'}

                required_hours = max(1, cls._safe_int(subject.get('hours_per_week'), default=1))

                if is_lab:
                    room_candidates = lab_rooms
                    if not room_candidates:
                        errors.append(
                            f"Cannot schedule lab '{subject_display}' for section {section_name}: "
                            'no laboratory room is configured for this institution.'
                        )
                        continue
                    if not consecutive_pairs:
                        errors.append(
                            f"Cannot schedule lab '{subject_display}' for section {section_name}: "
                            'no two consecutive time slots are available (labs must run 2 consecutive hours).'
                        )
                        continue
                    lab_session_count = -(-required_hours // 2)
                    if required_hours % 2:
                        warnings.append(
                            f"Lab '{subject_display}' has an odd weekly workload ({required_hours}h); "
                            f'scheduled as {lab_session_count} two-hour session(s) instead.'
                        )
                    for _ in range(lab_session_count):
                        placement = cls._next_available_lab_slot(
                            days, consecutive_pairs, room_candidates, teacher_name, section_name,
                            section_department, section.get('semester'), session_index, occupied_slots,
                        )
                        session_index += 1
                        if placement is None:
                            warnings.append(
                                f"Could not place a 2-hour lab session for '{subject_display}' "
                                f'({section_name}): every teacher/room/section combination for a '
                                'consecutive slot pair was already occupied this week.'
                            )
                            continue
                        day, first_slot, second_slot, room_name = placement
                        sessions.append({
                            'department': section_department,
                            'semester': str(section.get('semester') or departments[0].get('code') or '3'),
                            'section': section_name,
                            'batch': batch,
                            'teacher': teacher_name,
                            'subject': subject_name,
                            'subject_code': subject_code,
                            'subject_name': subject_name,
                            'subject_display': subject_display,
                            'room': room_name,
                            'day': day,
                            'start_time': first_slot['start_time'],
                            'end_time': second_slot['end_time'],
                            'duration_slots': 2,
                        })
                else:
                    room_candidates = lecture_rooms or rooms
                    for _ in range(required_hours):
                        day, slot, room_name = cls._next_available_slot(
                            days, ordered_time_slots, room_candidates, teacher_name, section_name,
                            section_department, section.get('semester'), session_index, occupied_slots,
                        )
                        session_index += 1
                        sessions.append({
                            'department': section_department,
                            'semester': str(section.get('semester') or departments[0].get('code') or '3'),
                            'section': section_name,
                            'batch': batch,
                            'teacher': teacher_name,
                            'subject': subject_name,
                            'subject_code': subject_code,
                            'subject_name': subject_name,
                            'subject_display': subject_display,
                            'room': room_name,
                            'day': day,
                            'start_time': slot['start_time'],
                            'end_time': slot['end_time'],
                            'duration_slots': 1,
                        })

        return {
            'sessions': sessions,
            'errors': errors,
            'warnings': warnings,
            'summary': {'total_sessions': len(sessions)},
        }

    @staticmethod
    def _safe_int(value, default: int) -> int:
        try:
            if value in (None, ''):
                return default
            return int(float(value))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _consecutive_slot_pairs(ordered_time_slots: List[Dict[str, str]]) -> List[tuple]:
        pairs = []
        for first, second in zip(ordered_time_slots, ordered_time_slots[1:]):
            if first.get('end_time') and first.get('end_time') == second.get('start_time'):
                pairs.append((first, second))
        return pairs

    @classmethod
    def _next_available_slot(cls, days, time_slots, rooms, teacher_name, section_name, department, semester, start_index, occupied):
        room_choices = rooms or [{'room_number': cls.PLACEHOLDERS['room']}]
        for offset in range(len(days) * len(time_slots) * len(room_choices)):
            position = start_index + offset
            day = days[position % len(days)]
            slot = time_slots[(position // len(days)) % len(time_slots)]
            room = room_choices[(position // (len(days) * len(time_slots))) % len(room_choices)].get('room_number')
            slot_key = (day, slot['start_time'], slot['end_time'])
            keys = {
                ('teacher', teacher_name.lower(), *slot_key),
                ('room', str(room).lower(), *slot_key),
                ('section', department.lower(), str(semester or '').lower(), section_name.lower(), *slot_key),
            }
            if not occupied.intersection(keys):
                occupied.update(keys)
                return day, slot, room
        slot = time_slots[start_index % len(time_slots)]
        return days[start_index % len(days)], slot, room_choices[start_index % len(room_choices)].get('room_number')

    @classmethod
    def _next_available_lab_slot(cls, days, consecutive_pairs, rooms, teacher_name, section_name, department, semester, start_index, occupied):
        room_choices = rooms or [{'room_number': cls.PLACEHOLDERS['room']}]
        total_combinations = len(days) * len(consecutive_pairs) * len(room_choices)
        for offset in range(total_combinations):
            position = start_index + offset
            day = days[position % len(days)]
            first_slot, second_slot = consecutive_pairs[(position // len(days)) % len(consecutive_pairs)]
            room = room_choices[(position // (len(days) * len(consecutive_pairs))) % len(room_choices)].get('room_number')
            slot_keys = (
                (day, first_slot['start_time'], first_slot['end_time']),
                (day, second_slot['start_time'], second_slot['end_time']),
            )
            keys = set()
            for slot_key in slot_keys:
                keys.add(('teacher', teacher_name.lower(), *slot_key))
                keys.add(('room', str(room).lower(), *slot_key))
                keys.add(('section', department.lower(), str(semester or '').lower(), section_name.lower(), *slot_key))
            if not occupied.intersection(keys):
                occupied.update(keys)
                return day, first_slot, second_slot, room
        return None

    @classmethod
    def _is_teacher_subject_mapping_sheet(cls, rows: List[List[str]], sheet_name: str) -> bool:
        normalized_name = cls._normalize_header(sheet_name)
        header_map = cls._find_header_map(rows, {'faculty_id', 'teacher', 'code', 'subject'})
        return ('mapping' in normalized_name or 'assignment' in normalized_name) and bool(
            {'faculty_id', 'code'} <= set(header_map) or {'teacher', 'code'} <= set(header_map)
        )

    @classmethod
    def _extract_teacher_subject_mappings(cls, rows: List[List[str]]) -> List[Dict[str, str]]:
        header_map = cls._find_header_map(rows, {'faculty_id', 'teacher', 'code', 'subject'})
        if not header_map:
            return []
        return [
            {
                'faculty_id': cls._get_value(row, header_map, 'faculty_id'),
                'teacher': cls._get_value(row, header_map, 'teacher'),
                'subject_code': cls._get_value(row, header_map, 'code', 'subject'),
            }
            for row in rows[header_map['header_index'] + 1:]
            if any(cell.strip() for cell in row)
        ]

    @classmethod
    def _apply_relationship_data(cls, parsed: Dict[str, object]) -> None:
        teacher_by_id = {
            teacher.get('faculty_id'): teacher.get('name')
            for teacher in parsed.get('teachers', [])
            if teacher.get('faculty_id') and teacher.get('name')
        }
        subject_teacher = {}
        for mapping in parsed.get('teacher_subject_mappings', []):
            teacher = mapping.get('teacher') or teacher_by_id.get(mapping.get('faculty_id'), '')
            subject_code = mapping.get('subject_code', '').strip().lower()
            if teacher and subject_code and subject_code not in subject_teacher:
                subject_teacher[subject_code] = teacher

        unique_subjects = []
        merged_subjects: Dict[str, Dict[str, str]] = {}
        for subject in parsed.get('subjects', []):
            code_key = (subject.get('code') or '').strip().lower()
            if not code_key:
                unique_subjects.append(subject)
                continue

            existing = merged_subjects.get(code_key)
            if existing is None:
                merged_subjects[code_key] = subject
                unique_subjects.append(subject)
                continue

            if subject.get('name') and not existing.get('name'):
                existing.update(subject)
            else:
                for field in ('department', 'semester', 'hours_per_week', 'requires_lab', 'batch', 'teacher'):
                    if not existing.get(field) and subject.get(field):
                        existing[field] = subject.get(field)

        parsed['subjects'] = unique_subjects

        for subject in parsed.get('subjects', []):
            subject['name'] = subject.get('name') or subject.get('code')
            subject['teacher'] = subject.get('teacher') or subject_teacher.get(subject.get('code', '').strip().lower(), '')

        for collection, keys in ((parsed.get('sections', []), ('name', 'semester', 'department')), (parsed.get('rooms', []), ('room_number',))):
            unique = []
            seen = set()
            for item in collection:
                key = tuple((item.get(field) or '').strip().lower() for field in keys)
                if key and key not in seen:
                    seen.add(key)
                    unique.append(item)
            collection[:] = unique

    @classmethod
    def _infer_sheet_kind(cls, rows: List[List[str]]) -> str:
        header_row = None
        for row in rows[:12]:
            normalized = [cls._normalize_header(cell) for cell in row]
            if any(normalized):
                header_row = normalized
                break
        if not header_row:
            return 'unknown'

        header_map = cls._find_header_map(rows, {
            'department', 'semester', 'section', 'teacher', 'subject', 'room', 'day', 'start_time', 'end_time',
            'weekly_hours', 'hours_per_week', 'requires_lab', 'room_type', 'capacity', 'slot_order', 'teacher_email'
        })
        if not header_map:
            return 'unknown'

        if {'department', 'semester', 'section', 'teacher', 'subject', 'room', 'day', 'start_time', 'end_time'} <= set(header_map):
            return 'schedule'
        if {'teacher', 'department'} <= set(header_map) or {'teacher', 'email'} <= set(header_map):
            return 'teachers'
        if {'subject', 'department'} <= set(header_map) or {'subject', 'code'} <= set(header_map):
            return 'subjects'
        if {'department', 'code'} <= set(header_map):
            return 'departments'
        if {'section', 'semester'} <= set(header_map) or {'section', 'department'} <= set(header_map):
            return 'sections'
        if {'room_number', 'capacity'} <= set(header_map) or {'room', 'room_type'} <= set(header_map):
            return 'rooms'
        if {'start_time', 'end_time', 'slot_order'} <= set(header_map):
            return 'time_slots'
        return 'unknown'

    @classmethod
    def _detect_sheet_kind(cls, rows: List[List[str]], sheet_name: str) -> str:
        normalized_name = cls._normalize_header(sheet_name)
        if 'teacher_subject' in normalized_name or 'faculty_subject' in normalized_name:
            return 'unknown'
        if 'availability' in normalized_name or 'constraint' in normalized_name:
            return 'unknown'

        schedule_columns = {
            'department', 'semester', 'section', 'teacher', 'subject', 'room', 'day', 'start_time', 'end_time'
        }
        header_map = cls._find_header_map(rows, schedule_columns)
        if header_map and schedule_columns.issubset(set(header_map)):
            return 'schedule'

        combined_header_map = cls._find_header_map(rows, {'teacher', 'subject', 'department', 'semester'})
        if combined_header_map and {'teacher', 'subject', 'department', 'semester'} <= set(combined_header_map):
            return 'schedule'

        if 'batch' in normalized_name or 'section' in normalized_name:
            return 'sections'
        if 'workload' in normalized_name or 'subject' in normalized_name:
            return 'subjects'
        if 'classroom' in normalized_name or 'room' in normalized_name:
            return 'rooms'
        if 'teacher' in normalized_name or 'faculty' in normalized_name:
            return 'teachers'
        joined = ' '.join(cell.lower() for row in rows[:6] for cell in row if cell).lower()
        if any(keyword in joined for keyword in cls.RESOURCE_SHEET_HINTS['teachers']):
            if 'teacher' in joined or 'faculty' in joined or 'staff' in joined:
                return 'teachers'
        if any(keyword in joined for keyword in cls.RESOURCE_SHEET_HINTS['subjects']):
            return 'subjects'
        if any(keyword in joined for keyword in cls.RESOURCE_SHEET_HINTS['departments']):
            return 'departments'
        if any(keyword in joined for keyword in cls.RESOURCE_SHEET_HINTS['sections']):
            return 'sections'
        if any(keyword in joined for keyword in cls.RESOURCE_SHEET_HINTS['rooms']):
            return 'rooms'
        if any(keyword in joined for keyword in cls.RESOURCE_SHEET_HINTS['time_slots']):
            return 'time_slots'
        if 'lab' in joined or 'laboratory' in joined or 'practical' in joined:
            return 'labs'
        if any(keyword in joined for keyword in ('timetable', 'schedule', 'session', 'allocation', 'class')):
            return 'schedule'
        return 'unknown'

    @classmethod
    def _extract_teacher_rows(cls, rows: List[List[str]]) -> List[Dict[str, str]]:
        header_map = cls._find_header_map(rows, {'teacher', 'name', 'department', 'email', 'faculty_id'})
        if not header_map:
            return []
        output: List[Dict[str, str]] = []
        for row in rows[header_map['header_index'] + 1:]:
            if not any(cell.strip() for cell in row):
                continue
            name = cls._get_value(row, header_map, 'teacher', 'name')
            if not name:
                continue
            output.append({
                'name': name,
                'faculty_id': cls._get_value(row, header_map, 'faculty_id'),
                'department': cls._get_value(row, header_map, 'department'),
                'email': cls._get_value(row, header_map, 'email'),
            })
        return output

    @classmethod
    def _extract_subject_rows(cls, rows: List[List[str]]) -> List[Dict[str, str]]:
        header_map = cls._find_header_map(
            rows,
            {'subject', 'code', 'department', 'semester', 'hours_per_week', 'requires_lab', 'room_type', 'batch'},
        )
        if not header_map:
            return []
        output: List[Dict[str, str]] = []
        for row in rows[header_map['header_index'] + 1:]:
            if not any(cell.strip() for cell in row):
                continue
            hours_per_week = cls._get_value(row, header_map, 'hours_per_week')
            if not hours_per_week:
                theory_hours = cls._safe_int(cls._get_value(row, header_map, 'theory_hours'), default=0)
                lab_hours = cls._safe_int(cls._get_value(row, header_map, 'lab_hours'), default=0)
                tutorial_hours = cls._safe_int(cls._get_value(row, header_map, 'tutorial_hours'), default=0)
                total_hours = theory_hours + lab_hours + tutorial_hours
                if total_hours:
                    hours_per_week = str(total_hours)
            if not hours_per_week:
                credits = cls._safe_int(cls._get_value(row, header_map, 'credits'), default=0)
                if credits:
                    hours_per_week = str(credits)

            subject = {
                'name': cls._get_value(row, header_map, 'subject', 'name'),
                'code': cls._get_value(row, header_map, 'code'),
                'department': cls._get_value(row, header_map, 'department'),
                'semester': cls._normalize_semester(cls._get_value(row, header_map, 'semester')),
                'hours_per_week': hours_per_week,
                'requires_lab': cls._get_value(row, header_map, 'requires_lab', 'room_type'),
                'batch': cls._get_value(row, header_map, 'batch'),
            }
            subject['semester'] = subject['semester'] or cls._infer_subject_semester(subject)
            output.append(subject)
        return output

    @classmethod
    def _infer_subject_semester(cls, subject: Dict[str, str]) -> str:
        code = str(subject.get('code') or subject.get('name') or '').strip().upper()
        if not code:
            return ''
        match = re.search(r'(?:BCS|BCK|BCSL|BRM|21[A-Z]{2,3})([357])', code)
        if match:
            return match.group(1)
        match = re.search(r'(\d)', code)
        return match.group(1) if match and match.group(1) in {'3', '5', '7'} else ''

    @classmethod
    def _extract_department_rows(cls, rows: List[List[str]]) -> List[Dict[str, str]]:
        header_map = cls._find_header_map(rows, {'department', 'code'})
        if not header_map:
            return []
        output: List[Dict[str, str]] = []
        for row in rows[header_map['header_index'] + 1:]:
            if not any(cell.strip() for cell in row):
                continue
            output.append({
                'name': cls._get_value(row, header_map, 'department', 'name'),
                'code': cls._get_value(row, header_map, 'code'),
            })
        return output

    @classmethod
    def _extract_section_rows(cls, rows: List[List[str]]) -> List[Dict[str, str]]:
        header_map = cls._find_header_map(rows, {'section', 'semester', 'department'})
        if not header_map:
            return []
        output: List[Dict[str, str]] = []
        for row in rows[header_map['header_index'] + 1:]:
            if not any(cell.strip() for cell in row):
                continue
            output.append({
                'name': cls._get_value(row, header_map, 'section', 'name'),
                'semester': cls._normalize_semester(cls._get_value(row, header_map, 'semester')),
                'department': cls._get_value(row, header_map, 'department'),
            })
        return output

    @classmethod
    def _extract_room_rows(cls, rows: List[List[str]], room_type: str = 'lecture') -> List[Dict[str, str]]:
        header_map = cls._find_header_map(rows, {'room_number', 'room', 'capacity', 'room_type'})
        if not header_map:
            return []
        output: List[Dict[str, str]] = []
        for row in rows[header_map['header_index'] + 1:]:
            if not any(cell.strip() for cell in row):
                continue
            output.append({
                'room_number': cls._get_value(row, header_map, 'room_number', 'room'),
                'capacity': cls._get_value(row, header_map, 'capacity'),
                'room_type': cls._get_value(row, header_map, 'room_type') or room_type,
            })
        return output

    @classmethod
    def _extract_time_slot_rows(cls, rows: List[List[str]]) -> List[Dict[str, str]]:
        header_map = cls._find_header_map(rows, {'start_time', 'end_time', 'slot_order'})
        if not header_map:
            return []
        output: List[Dict[str, str]] = []
        for row in rows[header_map['header_index'] + 1:]:
            if not any(cell.strip() for cell in row):
                continue
            output.append({
                'start_time': cls._get_value(row, header_map, 'start_time'),
                'end_time': cls._get_value(row, header_map, 'end_time'),
                'slot_order': cls._get_value(row, header_map, 'slot_order'),
            })
        return output

    @classmethod
    def _extract_schedule_rows(cls, rows: List[List[str]]) -> List[Dict[str, str]]:
        header_map = cls._find_header_map(
            rows,
            {'department', 'semester', 'section', 'teacher', 'subject', 'code', 'room', 'day',
             'start_time', 'end_time', 'batch'},
        )
        if header_map and {'department', 'semester', 'section', 'teacher', 'subject', 'room', 'day', 'start_time', 'end_time'} <= set(header_map):
            return cls._extract_standard_schedule_rows(rows, header_map)

        combined_header_map = cls._find_header_map(
            rows,
            {'teacher', 'subject', 'department', 'semester', 'hours_per_week', 'room', 'classroom_name'}
        )
        if combined_header_map and {'teacher', 'subject', 'department', 'semester'} <= set(combined_header_map):
            return cls._extract_combined_schedule_rows(rows, combined_header_map)

        return []

    @classmethod
    def _extract_standard_schedule_rows(cls, rows: List[List[str]], header_map: Dict[str, object]) -> List[Dict[str, str]]:
        output: List[Dict[str, str]] = []
        for row in rows[header_map['header_index'] + 1:]:
            if not any(cell.strip() for cell in row):
                continue
            subject_name = cls._get_value(row, header_map, 'subject')
            subject_code = cls._get_value(row, header_map, 'code')
            batch_value = cls._get_value(row, header_map, 'batch')
            batches = [b.strip() for b in re.split(r'[,;/|]+', batch_value) if b.strip()] if batch_value else ['']
            if batch_value:
                named_batches = [b for b in batches if re.fullmatch(r'(?i)B[1-9][0-9]*', b)]
                batches = named_batches or batches
            for batch in batches:
                output.append({
                    'department': cls._get_value(row, header_map, 'department'),
                    'semester': cls._get_value(row, header_map, 'semester'),
                    'section': cls._get_value(row, header_map, 'section'),
                    'teacher': cls._get_value(row, header_map, 'teacher'),
                    'subject': subject_name or subject_code,
                    'subject_code': subject_code,
                    'subject_name': subject_name,
                    'subject_display': cls._combine_subject_display(subject_code, subject_name),
                    'batch': batch,
                    'room': cls._get_value(row, header_map, 'room'),
                    'day': cls._get_value(row, header_map, 'day'),
                    'start_time': cls._get_value(row, header_map, 'start_time'),
                    'end_time': cls._get_value(row, header_map, 'end_time'),
                })
        return output

    @classmethod
    def _extract_combined_schedule_rows(cls, rows: List[List[str]], header_map: Dict[str, object]) -> List[Dict[str, str]]:
        output: List[Dict[str, str]] = []
        for row in rows[header_map['header_index'] + 1:]:
            if not any(cell.strip() for cell in row):
                continue
            teacher_name = cls._get_value(row, header_map, 'teacher', 'faculty_name')
            subject_name = cls._get_value(row, header_map, 'subject', 'course_name', 'course')
            department = cls._get_value(row, header_map, 'department', 'dept')
            semester = cls._normalize_semester(cls._get_value(row, header_map, 'semester'))
            section = cls._get_value(row, header_map, 'section', 'class', 'class_section') or 'A'
            room = cls._get_value(row, header_map, 'room', 'classroom_name', 'room_name') or '101'
            if not teacher_name or not subject_name or not department or not semester:
                continue
            hours = cls._safe_int(cls._get_value(row, header_map, 'hours_per_week', 'weekly_hours', 'workload'), default=1)
            for _ in range(max(1, hours)):
                output.append({
                    'department': department,
                    'semester': semester,
                    'section': section,
                    'teacher': teacher_name,
                    'subject': subject_name,
                    'subject_code': '',
                    'subject_name': subject_name,
                    'subject_display': subject_name,
                    'batch': '',
                    'room': room,
                    'day': 'Monday',
                    'start_time': '09:00',
                    'end_time': '10:00',
                })
        return output

    @staticmethod
    def _normalize_semester(value: str) -> str:
        if not value:
            return ''
        normalized = str(value).strip().lower()
        if normalized.startswith('semester'):
            digits = ''.join(ch for ch in normalized if ch.isdigit())
            return digits
        if normalized.startswith('sem'):
            digits = ''.join(ch for ch in normalized if ch.isdigit())
            return digits
        return normalized

    @staticmethod
    def _combine_subject_display(code: str, name: str) -> str:
        code = (code or '').strip()
        name = (name or '').strip()
        if code and name:
            return f'{code} - {name}'
        return name or code

    @classmethod
    def _find_header_map(cls, rows: List[List[str]], candidates: set) -> Dict[str, object]:
        for index, row in enumerate(rows[:12]):
            normalized = [cls._normalize_header(cell) for cell in row]
            if not any(normalized):
                continue
            header_map = {}
            for column_index, cell in enumerate(normalized):
                canonical = cls.COLUMN_ALIASES.get(cell, cell)
                if canonical in candidates and canonical not in header_map:
                    header_map[canonical] = column_index
            if header_map:
                return {'header_index': index, **header_map}
        return {}

    @classmethod
    def _get_value(cls, row: List[str], header_map: Dict[str, object], *candidate_names: str) -> str:
        for candidate in candidate_names:
            column_index = header_map.get(candidate)
            if column_index is None or column_index >= len(row):
                continue
            value = cls._clean_cell(row[column_index])
            if value:
                return value
        return ''

    @staticmethod
    def _normalize_header(value: str) -> str:
        return re.sub(r'[^a-z0-9]+', '_', value.strip().lower()).strip('_')

    @classmethod
    def _default_time_slots(cls) -> List[Dict[str, str]]:
        return [
            {'start_time': '09:00', 'end_time': '10:00', 'slot_order': '1'},
            {'start_time': '10:00', 'end_time': '11:00', 'slot_order': '2'},
            {'start_time': '11:20', 'end_time': '12:20', 'slot_order': '3'},
            {'start_time': '12:20', 'end_time': '13:20', 'slot_order': '4'},
            {'start_time': '14:00', 'end_time': '15:00', 'slot_order': '5'},
            {'start_time': '15:00', 'end_time': '16:00', 'slot_order': '6'},
            {'start_time': '16:00', 'end_time': '17:00', 'slot_order': '7'},
        ]

    @classmethod
    def _to_csv(cls, rows: List[Dict[str, str]]) -> str:
        buffer = io.StringIO()
        fieldnames = list(dict.fromkeys([
            *cls.REQUIRED_COLUMNS,
            *cls.COMBINED_DATASET_COLUMNS,
            *[key for row in rows for key in row.keys()],
        ]))
        writer = csv.DictWriter(buffer, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        return buffer.getvalue()

    @classmethod
    def _sheet_values(cls, worksheet) -> List[List[str]]:
        values: List[List[str]] = []
        rows = list(worksheet.iter_rows(values_only=False))
        merged_values = {}
        merged_ranges = getattr(getattr(worksheet, 'merged_cells', None), 'ranges', ())
        for merged_range in merged_ranges:
            anchor = worksheet.cell(merged_range.min_row, merged_range.min_col).value
            if anchor is not None:
                for row_number in range(merged_range.min_row, merged_range.max_row + 1):
                    for column_number in range(merged_range.min_col, merged_range.max_col + 1):
                        merged_values[(row_number, column_number)] = cls._clean_cell(anchor)
        for row in rows:
            cleaned = []
            for cell in row:
                merged = merged_values.get((cell.row, cell.column))
                cleaned.append(merged if merged is not None else cls._clean_cell(cell.value))
            values.append(cleaned)
        return values

    @staticmethod
    def _typed_sheet_values(worksheet) -> List[List[object]]:
        rows = [list(row) for row in worksheet.iter_rows(values_only=True)]
        for merged_range in getattr(getattr(worksheet, 'merged_cells', None), 'ranges', ()):
            anchor = worksheet.cell(merged_range.min_row, merged_range.min_col).value
            if anchor is None:
                continue
            for row_index in range(merged_range.min_row - 1, merged_range.max_row):
                for column_index in range(merged_range.min_col - 1, merged_range.max_col):
                    rows[row_index][column_index] = anchor
        return rows

    @staticmethod
    def _clean_cell(value) -> str:
        if value is None:
            return ''
        if isinstance(value, time):
            return value.strftime('%H:%M')
        if isinstance(value, datetime):
            return value.strftime('%H:%M')
        return str(value).strip()