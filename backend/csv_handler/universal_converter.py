"""Universal dataset converter for CSV and Excel timetable uploads.

Converts arbitrary tabular CSVs, stacked multi-table CSVs (like RVITM relational
exports), and college timetable matrix grids (days x slots + course/faculty legend)
into canonical relational datasets or normalized schedule CSVs.
"""

import csv
import io
import re
from typing import Dict, List, Optional, Tuple


class UniversalDatasetConverter:
    """Detect and normalize diverse CSV/Excel timetable formats automatically."""

    RELATIONAL_SIGNATURES = {
        'batches': {'batch_id', 'batch'},
        'classrooms': {'room_id', 'room_number'},
        'faculty': {'faculty_id', 'faculty_name'},
        'faculty_availability': {'faculty_id', 'day', 'start_time', 'end_time', 'status'},
        'faculty_subject': {'faculty_id', 'subject_code'},
        'programs': {'program_id', 'program_name'},
        'room_availability': {'room_id', 'day', 'start_time', 'end_time', 'status'},
        'sections': {'section_id', 'section', 'strength'},
        'semester_subjects': {'semester', 'subject_code', 'mandatory'},
        'subjects': {'subject_code', 'subject_name'},
        'timetable_slots': {'slot_id', 'start_time', 'end_time'},
    }

    DAY_TOKENS = {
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

    DEFAULT_SLOTS = [
        ('09:00', '10:00'),
        ('10:00', '11:00'),
        ('11:20', '12:20'),
        ('12:20', '13:20'),
        ('14:00', '15:00'),
        ('15:00', '16:00'),
        ('16:00', '17:00'),
    ]

    @staticmethod
    def detect_binary_spreadsheet(file_path: str) -> Optional[str]:
        """Return '.xlsx' or '.xls' if file magic bytes indicate a binary Excel file."""
        try:
            with open(file_path, 'rb') as handle:
                header = handle.read(8)
        except OSError:
            return None
        if header.startswith(b'PK\x03\x04') or header.startswith(b'PK\x05\x06'):
            return '.xlsx'
        if header.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
            return '.xls'
        return None

    @staticmethod
    def _norm_header(value: str) -> str:
        return re.sub(r'[^a-z0-9]+', '_', str(value or '').strip().lower()).strip('_')

    @classmethod
    def _classify_relational_header(cls, row: List[str]) -> Optional[str]:
        headers = {cls._norm_header(cell) for cell in row if str(cell or '').strip()}
        if len(headers) < 2:
            return None
        best_key = None
        best_score = 0
        for sheet_key, sig in cls.RELATIONAL_SIGNATURES.items():
            if sig <= headers:
                score = len(sig)
                # Disambiguate faculty vs faculty_subject vs faculty_availability
                if sheet_key == 'faculty' and 'subject_code' in headers:
                    continue
                if sheet_key == 'subjects' and 'faculty_id' in headers:
                    continue
                if sheet_key == 'batches' and 'strength' in headers:
                    continue
                if score > best_score:
                    best_score = score
                    best_key = sheet_key
        return best_key

    @classmethod
    def try_parse_stacked_relational_csv(cls, csv_content: str) -> Optional[Dict]:
        """Parse a CSV containing one or more stacked relational tables into a relational dataset."""
        rows = list(csv.reader(io.StringIO(csv_content)))
        if not rows:
            return None

        table_starts: List[Tuple[int, str, List[str]]] = []
        for idx, row in enumerate(rows):
            table_key = cls._classify_relational_header(row)
            if table_key:
                table_starts.append((idx, table_key, [str(c or '').strip() for c in row]))

        if not table_starts:
            return None

        # Only treat as stacked relational if we found >= 2 relational tables (or 1 non-schedule relational table)
        if len(table_starts) == 1 and table_starts[0][1] not in {
            'faculty', 'subjects', 'classrooms', 'sections', 'batches', 'programs', 'timetable_slots'
        }:
            return None

        from csv_handler.excel_table_parser import ExcelTableParser

        parsed: Dict[str, object] = {
            'is_relational_workbook': False,
            'sheets': [],
            'data': {},
            'errors': [],
            'worksheet_counts': [],
        }

        for i, (start_idx, sheet_key, headers) in enumerate(table_starts):
            end_idx = table_starts[i + 1][0] if i + 1 < len(table_starts) else len(rows)
            block_rows = rows[start_idx + 1:end_idx]
            header_map = {}
            for col_idx, header in enumerate(headers):
                normalized = re.sub(r'[^a-z0-9]+', '', header.lower())
                canonical = ExcelTableParser.DATASET_COLUMN_ALIASES.get(
                    normalized,
                    re.sub(r'[^a-z0-9]+', '_', header.lower()).strip('_'),
                )
                if canonical and canonical not in header_map:
                    header_map[canonical] = col_idx

            records = []
            for offset, row in enumerate(block_rows, start=start_idx + 2):
                if not any(str(c or '').strip() for c in row):
                    continue
                # Stop if another table-like section (e.g., RVITM header) begins
                joined = ' '.join(str(c or '') for c in row).lower()
                if 'rv institute of technology' in joined or 'course & course code' in joined:
                    break
                values = {}
                raw_values = {}
                for canonical_col, col_idx in header_map.items():
                    if col_idx >= len(row):
                        continue
                    raw_val = row[col_idx]
                    source_header = headers[col_idx]
                    raw_values[source_header] = raw_val
                    normalized_val, _err = ExcelTableParser._normalize_dataset_value(
                        sheet_key, canonical_col, raw_val
                    )
                    values[canonical_col] = normalized_val
                # Require at least one primary identifier
                if not any(values.get(f) not in (None, '') for f in values):
                    continue
                records.append({
                    'sheet_name': sheet_key,
                    'row_number': offset,
                    'values': values,
                    'raw_values': raw_values,
                })

            if records:
                parsed['data'].setdefault(sheet_key, []).extend(records)
                parsed['sheets'].append({
                    'name': sheet_key,
                    'key': sheet_key,
                    'row_count': len(records),
                    'records': records,
                })
                parsed['worksheet_counts'].append({
                    'name': sheet_key,
                    'record_count': len(records),
                })

        present = set(parsed['data'])
        if {'faculty', 'subjects', 'sections'} <= present or (
            'programs' in present and len(present) >= 2
        ):
            parsed['is_relational_workbook'] = True
            return parsed
        return None

    @classmethod
    def _parse_time_range(cls, text: str) -> Optional[Tuple[str, str]]:
        cleaned = re.sub(r'\s*\(.*?\)\s*', '', str(text or '')).strip()
        match = re.search(
            r'(\d{1,2})[.:](\d{2})\s*[-–—to]+\s*(\d{1,2})[.:](\d{2})',
            cleaned,
            re.IGNORECASE,
        )
        if not match:
            return None
        sh, sm, eh, em = int(match.group(1)), int(match.group(2)), int(match.group(3)), int(match.group(4))
        # Afternoon heuristic for 12-hour college grids (01:00..05:30 -> 13:00..17:30)
        if 1 <= sh <= 6:
            sh += 12
        if 1 <= eh <= 6:
            eh += 12
        if eh < sh:
            eh += 12
        if not (0 <= sh <= 23 and 0 <= eh <= 23):
            return None
        return f'{sh:02d}:{sm:02d}', f'{eh:02d}:{em:02d}'

    @classmethod
    def try_parse_college_grid_rows(cls, rows: List[List[str]]) -> List[Dict[str, str]]:
        """Parse college timetable grid blocks (e.g., RVITM format) into flat schedule rows."""
        if not rows:
            return []

        # Split into timetable blocks whenever 'TIME' / 'DAY' or 'Department :' appears
        block_indices = []
        for idx, row in enumerate(rows):
            joined = ' '.join(str(c or '') for c in row)
            if re.search(r'TIME\s*\n?\s*DAY', joined, re.IGNORECASE):
                block_indices.append(idx)

        if not block_indices:
            return []

        all_schedule_rows: List[Dict[str, str]] = []
        for b_pos, time_row_idx in enumerate(block_indices):
            prev_end = block_indices[b_pos - 1] + 1 if b_pos > 0 else 0
            next_start = block_indices[b_pos + 1] if b_pos + 1 < len(block_indices) else len(rows)

            # Metadata from preceding ~6 lines
            meta_rows = rows[max(prev_end, time_row_idx - 6):time_row_idx]
            department = 'CSE'
            semester = '3'
            section = 'A'
            home_room = 'Room 101'
            for mrow in meta_rows:
                for cell in mrow:
                    text = str(cell or '').strip()
                    if not text:
                        continue
                    dept_match = re.search(r'Department\s*:\s*([A-Za-z &]+)', text, re.I)
                    if dept_match:
                        raw_dept = dept_match.group(1).strip()
                        department = 'CSE' if 'computer' in raw_dept.lower() else raw_dept[:12]
                    sem_match = re.search(r'Semester\s*:\s*(\d+)', text, re.I)
                    if sem_match:
                        semester = sem_match.group(1)
                    else:
                        roman_sem = re.search(r'\b(III|V|VII)\s*Sem\b', text, re.I)
                        if roman_sem:
                            semester = {'III': '3', 'V': '5', 'VII': '7'}[roman_sem.group(1).upper()]
                    sec_match = re.search(r'Section\s*:\s*([A-Za-z0-9]+)', text, re.I)
                    if sec_match:
                        section = sec_match.group(1).upper()
                    room_match = re.search(r'Class\s*Room\s*:\s*([A-Za-z0-9 -]+)', text, re.I)
                    if room_match and room_match.group(1).strip():
                        home_room = room_match.group(1).strip()

            # Build slot map from time_row_idx (and optionally time_row_idx+1)
            slot_cols: Dict[int, Tuple[str, str]] = {}
            time_row = rows[time_row_idx]
            for col_idx, cell in enumerate(time_row):
                text = str(cell or '').strip()
                if 'lunch' in text.lower() or 'break' in text.lower():
                    continue
                parsed_range = cls._parse_time_range(text)
                if parsed_range:
                    slot_cols[col_idx] = parsed_range

            # Legend parsing: look below the day rows for Course & Course code / Abbreviation / Staff Name
            block_slice = rows[time_row_idx + 1:next_start]
            abbrev_to_subject: Dict[str, Tuple[str, str]] = {}
            abbrev_to_teacher: Dict[str, str] = {}
            initials_to_name: Dict[str, str] = {}

            for lrow in block_slice:
                # Two-column legend layout: cols (0..3) and cols (5..8)
                for offset in (0, 5):
                    if offset + 3 >= len(lrow):
                        continue
                    course_cell = str(lrow[offset] or '').strip()
                    abbr_cell = str(lrow[offset + 2] or '').strip() if offset + 2 < len(lrow) else ''
                    staff_cell = str(lrow[offset + 3] or '').strip() if offset + 3 < len(lrow) else ''
                    if not course_cell or 'course & course code' in course_cell.lower():
                        continue
                    code_match = re.search(r'\(([A-Za-z0-9 ]+)\)\s*$', course_cell)
                    sub_code = re.sub(r'\s+', '', code_match.group(1)).upper() if code_match else ''
                    sub_name = re.sub(r'\s*\([^)]*\)\s*$', '', course_cell).strip()
                    abbr_key = re.sub(r'\s*\([^)]*\)\s*', '', abbr_cell).strip().upper()
                    if abbr_key and (sub_code or sub_name):
                        abbrev_to_subject[abbr_key] = (sub_code or abbr_key, sub_name or abbr_key)
                    if staff_cell and 'all faculty' not in staff_cell.lower():
                        # Extract initials mapping like Dr Syeda Aiyesha U (SAU)
                        for m in re.finditer(r'([A-Za-z.\s]+?)\s*\(([A-Z]{2,4})\)', staff_cell):
                            full = re.sub(r'^(?:Theory|Lab)\s*:\s*', '', m.group(1)).strip()
                            init = m.group(2).strip().upper()
                            if full and init:
                                initials_to_name[init] = full
                        if abbr_key and abbr_key not in abbrev_to_teacher:
                            clean_staff = re.sub(r'^(?:Theory|Lab)\s*:\s*', '', staff_cell).split(',')[0].strip()
                            clean_staff = re.sub(r'\s*\([^)]*\)', '', clean_staff).strip()
                            if clean_staff:
                                abbrev_to_teacher[abbr_key] = clean_staff

            # Parse day rows
            current_day = None
            for drow in block_slice:
                first_cell = str(drow[0] or '').strip().lower()
                if first_cell in cls.DAY_TOKENS:
                    current_day = cls.DAY_TOKENS[first_cell]
                elif first_cell and any(k in first_cell for k in ('lab timings', 'course & course code', 'tto')):
                    break
                if not current_day or current_day == 'Saturday':
                    continue

                for col_idx, (start_t, end_t) in sorted(slot_cols.items()):
                    if col_idx >= len(drow):
                        continue
                    cell_text = str(drow[col_idx] or '').strip()
                    if not cell_text or cell_text.upper() in {'SHORT BREAK', 'LUNCH', 'LUNCH BREAK', '-'}:
                        continue

                    # Parallel lab batches separated by '/'
                    if '/' in cell_text and re.search(r'\(B\d\)', cell_text, re.I):
                        parts = [p.strip() for p in cell_text.split('/') if p.strip()]
                        # Calculate 2-hour lab end time
                        sh_int = int(start_t.split(':')[0])
                        lab_end = f'{sh_int + 2:02d}:{start_t.split(":")[1]}'
                        for b_idx, part in enumerate(parts):
                            m = re.match(r'^([A-Za-z0-9 ]+?)\s*\((B\d)\)\s*(.*)$', part, re.I)
                            if not m:
                                continue
                            abbr = m.group(1).strip().upper()
                            batch = m.group(2).strip().upper()
                            staff_inits = [s.strip().upper() for s in re.split(r'[,;]+', m.group(3)) if s.strip()]
                            sub_code, sub_name = abbrev_to_subject.get(abbr, (abbr, abbr))
                            teacher_name = initials_to_name.get(staff_inits[0], staff_inits[0]) if staff_inits else abbrev_to_teacher.get(abbr, 'Faculty')
                            all_schedule_rows.append({
                                'department': department,
                                'semester': semester,
                                'section': section,
                                'teacher': teacher_name,
                                'subject': sub_name,
                                'subject_code': sub_code,
                                'batch': batch,
                                'room': f'Lab-{b_idx + 1}',
                                'room_type': 'Lab',
                                'subject_type': 'Lab',
                                'requires_lab': 'Yes',
                                'day': current_day,
                                'start_time': start_t,
                                'end_time': lab_end,
                            })
                    else:
                        # Theory cell e.g. 'DSA (BCS 304)' or '(L314) CNS (21CS733)'
                        room_override = None
                        clean_cell = cell_text
                        leading_room = re.match(r'^\(([A-Za-z0-9 -]+)\)\s*(.+)$', clean_cell)
                        if leading_room:
                            room_override = leading_room.group(1).strip()
                            clean_cell = leading_room.group(2).strip()
                        code_m = re.search(r'\(([A-Za-z0-9 ]+)\)\s*$', clean_cell)
                        abbr = re.sub(r'\s*\([^)]*\)\s*', '', clean_cell).strip().upper()
                        sub_code = re.sub(r'\s+', '', code_m.group(1)).upper() if code_m else ''
                        mapped_code, mapped_name = abbrev_to_subject.get(abbr, (sub_code or abbr, abbr))
                        teacher_name = abbrev_to_teacher.get(abbr, 'Faculty')
                        all_schedule_rows.append({
                            'department': department,
                            'semester': semester,
                            'section': section,
                            'teacher': teacher_name,
                            'subject': mapped_name,
                            'subject_code': mapped_code or sub_code,
                            'batch': '',
                            'room': room_override or (home_room if home_room.lower() != 'floating' else 'L3-14'),
                            'room_type': 'Lecture',
                            'subject_type': 'Theory',
                            'requires_lab': 'No',
                            'day': current_day,
                            'start_time': start_t,
                            'end_time': end_t,
                        })

        return all_schedule_rows

    @classmethod
    def csv_grid_to_csv_text(cls, csv_content: str) -> Optional[str]:
        rows = list(csv.reader(io.StringIO(csv_content)))
        schedule_rows = cls.try_parse_college_grid_rows(rows)
        if not schedule_rows:
            return None
        fieldnames = [
            'department', 'semester', 'section', 'teacher', 'subject',
            'subject_code', 'batch', 'room', 'room_type', 'subject_type',
            'requires_lab', 'day', 'start_time', 'end_time',
        ]
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(schedule_rows)
        return buf.getvalue()
