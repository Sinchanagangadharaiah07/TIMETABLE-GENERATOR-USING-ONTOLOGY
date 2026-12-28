import ExcelJS from 'exceljs';
import jsPDF from 'jspdf';
import autoTable from 'jspdf-autotable';

const DAY_ORDER = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const DAY_INDEX = DAY_ORDER.reduce((acc, d, i) => ({ ...acc, [d]: i }), {});
const SUBJECT_TIMELINE_COLUMNS = [
  { type: 'slot', key: 'slot-09:00-10:00', label: '09:00 - 10:00', startTime: '09:00', endTime: '10:00' },
  { type: 'slot', key: 'slot-10:00-11:00', label: '10:00 - 11:00', startTime: '10:00', endTime: '11:00' },
  { type: 'break', key: 'break-11:00-11:20', label: 'Short Break', startTime: '11:00', endTime: '11:20' },
  { type: 'slot', key: 'slot-11:20-12:20', label: '11:20 - 12:20', startTime: '11:20', endTime: '12:20' },
  { type: 'slot', key: 'slot-12:20-13:20', label: '12:20 - 13:20', startTime: '12:20', endTime: '13:20' },
  { type: 'break', key: 'break-13:20-14:00', label: 'Lunch Break', startTime: '13:20', endTime: '14:00' },
  { type: 'slot', key: 'slot-14:00-15:00', label: '14:00 - 15:00', startTime: '14:00', endTime: '15:00' },
  { type: 'slot', key: 'slot-15:00-16:00', label: '15:00 - 16:00', startTime: '15:00', endTime: '16:00' },
  { type: 'slot', key: 'slot-16:00-17:00', label: '16:00 - 17:00', startTime: '16:00', endTime: '17:00' },
];

const sanitizeFilenameSegment = (value) => String(value || 'All')
  .replace(/[^a-zA-Z0-9_-]/g, '_')
  .replace(/_+/g, '_')
  .replace(/^_+|_+$/g, '')
  .slice(0, 32) || 'All';

const formatDateLabel = (date) => new Date(date).toLocaleDateString(undefined, {
  year: 'numeric',
  month: 'long',
  day: 'numeric',
});

const formatDateForFilename = (date) => new Date(date).toISOString().split('T')[0];

const safeSheetName = (value, fallback) => {
  const cleaned = String(value || fallback || 'Sheet')
    .replace(/[\\/*?:[\]]/g, '-')
    .slice(0, 31);
  return cleaned || fallback || 'Sheet';
};

const isLabSession = (session) => Boolean(
  session && session.is_lab
);

const getSessionSpan = (cellSessions) => {
  if (!cellSessions || cellSessions.length === 0) return 1;
  return Math.max(
    1,
    ...cellSessions.map((s) => (
      isLabSession(s) ? Math.max(2, Number(s.duration_slots || 2)) : Number(s.duration_slots || 1)
    )),
  );
};

const formatFacultyNames = (session) => [session.teacher, session.secondary_teacher]
  .map((n) => String(n || '').trim())
  .filter(Boolean)
  .join(' / ') || 'Faculty TBD';

const formatTimeRange = (session) => {
  const raw = session.time_slot_display || (
    session.start_time && session.end_time ? `${session.start_time}–${session.end_time}` : session.time_slot || ''
  );
  return String(raw).replace(/\s*-\s*/g, '–');
};

export const getTimetableCellLines = (cellSessions) => (cellSessions || []).flatMap((session, index) => {
  const lines = [];
  const code = String(session.subject_code || '').trim();
  const subjectName = String(session.subject || session.subject_name || '').trim();
  if (index > 0) lines.push({ text: '', bold: false });
  if (code) lines.push({ text: code, bold: false });
  if (subjectName) lines.push({ text: subjectName, bold: true });
  if (!code && !subjectName) lines.push({ text: 'Subject', bold: false });
  if (session._showSection && session.section) {
    lines.push({ text: `Section ${session.section}`, bold: false });
  }
  lines.push({ text: formatFacultyNames(session), bold: false });
  if (session.batch) {
    lines.push({ text: `Batch: ${session.batch}`, bold: false });
  } else if (session._requiresBatch) {
    lines.push({ text: 'Batch: Unassigned', bold: false });
  }
  if (isLabSession(session) || session.lab_room || session._requiresBatch) {
    const room = String(session.room || session.room_number || session.lab_room || '').trim();
    if (room) lines.push({ text: `Lab: ${room}`, bold: false });
  }
  return lines;
});

export const getExcelTimetableCellValue = (cellSessions) => ({
  richText: getTimetableCellLines(cellSessions).map((line) => ({
    text: line.text ? `${line.text}\n` : '\n',
    ...(line.bold ? { font: { bold: true } } : {}),
  })),
});

const collectAllSessionsFromSections = (sections) => {
  const seen = new Set();
  const all = [];
  (sections || []).forEach((section) => {
    (section.grid || []).forEach((dayRow) => {
      (dayRow.cells || []).forEach((cellSessions) => {
        (cellSessions || []).forEach((session) => {
          const dedupKey = session.id || [
            section.semesterName,
            section.sectionName,
            session.day_of_week || dayRow.day,
            session.start_time,
            session.end_time,
            session.subject_code,
            session.batch,
            session.teacher,
          ].join('::');
          if (!seen.has(dedupKey)) {
            seen.add(dedupKey);
            all.push({
              ...session,
              _sectionName: session.section || section.sectionName || '',
              _semesterName: session.semester || section.semesterName || '',
            });
          }
        });
      });
    });
  });
  return all;
};

export const buildConsolidatedSubjectSection = ({
  sessions = [],
  subjectCode = '',
  subjectName = '',
  semesterName = '',
  departmentName = '',
  requiresBatch = false,
}) => {
  const seen = new Set();
  const consolidatedSessions = [];
  sessions.forEach((session) => {
    if (!session.day_of_week || !session.start_time) return;
    const sectionName = String(session.section || '').trim();
    const identity = session.id || [
      session.subject_id || session.subject_code || subjectCode,
      session.section_id || sectionName,
      session.day_of_week,
      session.start_time,
      session.end_time,
      session.batch,
      session.teacher_id || session.teacher,
      session.room_id || session.room,
    ].join('::');
    if (seen.has(identity)) return;
    seen.add(identity);
    consolidatedSessions.push({ ...session, _showSection: true, _requiresBatch: requiresBatch || Boolean(session.is_lab) });
  });

  const grid = DAY_ORDER.slice(0, 5).map((day) => ({
    day,
    cells: SUBJECT_TIMELINE_COLUMNS.map((column) => {
      if (column.type === 'break') return [];
      return consolidatedSessions
        .filter((session) => session.day_of_week === day && session.start_time === column.startTime)
        .sort((a, b) => (
          String(a.section || '').localeCompare(String(b.section || ''))
          || String(a.batch || '').localeCompare(String(b.batch || ''))
          || String(a.teacher || '').localeCompare(String(b.teacher || ''))
        ));
    }),
  }));

  return {
    departmentName: departmentName || consolidatedSessions[0]?.department || 'Department',
    semesterName: semesterName || consolidatedSessions[0]?.semester || 'Semester',
    sectionName: 'All Sections',
    subjectTitle: subjectCode && subjectName ? `${subjectCode} – ${subjectName}` : (subjectCode || subjectName),
    timelineColumns: SUBJECT_TIMELINE_COLUMNS,
    grid,
  };
};

const groupLabsBySubject = (sessions) => {
  const labs = sessions.filter(isLabSession);
  const bySubject = new Map();
  labs.forEach((session) => {
    const code = String(session.subject_code || '').trim();
    const name = String(session.subject || session.subject_name || '').trim();
    const key = code || name || session.subject_id || 'Lab';
    if (!bySubject.has(key)) {
      bySubject.set(key, {
        key,
        code,
        name: name || code || 'Laboratory',
        heading: code && name ? `${code} – ${name}` : (code || name || 'Laboratory'),
        rows: [],
      });
    }
    bySubject.get(key).rows.push(session);
  });

  const groups = Array.from(bySubject.values()).sort((a, b) => a.heading.localeCompare(b.heading));
  groups.forEach((group) => {
    group.rows.sort((a, b) => {
      const dayDiff = (DAY_INDEX[a.day_of_week] ?? 99) - (DAY_INDEX[b.day_of_week] ?? 99);
      if (dayDiff !== 0) return dayDiff;
      const timeDiff = String(a.start_time || '').localeCompare(String(b.start_time || ''));
      if (timeDiff !== 0) return timeDiff;
      const secDiff = String(a._sectionName || '').localeCompare(String(b._sectionName || ''));
      if (secDiff !== 0) return secDiff;
      return String(a.batch || '').localeCompare(String(b.batch || ''));
    });
  });
  return groups;
};

const toMinutes = (hhmm) => {
  const [h, m] = String(hhmm || '').split(':').map(Number);
  if (Number.isNaN(h) || Number.isNaN(m)) return null;
  return h * 60 + m;
};

const sessionsOverlap = (a, b) => {
  if (!a.day_of_week || a.day_of_week !== b.day_of_week) return false;
  const aStart = toMinutes(a.start_time);
  const aEnd = toMinutes(a.end_time);
  const bStart = toMinutes(b.start_time);
  const bEnd = toMinutes(b.end_time);
  if (aStart == null || aEnd == null || bStart == null || bEnd == null) return false;
  return aStart < bEnd && bStart < aEnd;
};

const validateSectionAllocations = (sessions) => {
  const issues = [];
  const labelOf = (s) => `${s._semesterName ? `${s._semesterName} ` : ''}Sec ${s._sectionName || '?'}`.trim();

  // 1. Batch / Section clashes
  for (let i = 0; i < sessions.length; i += 1) {
    for (let j = i + 1; j < sessions.length; j += 1) {
      const a = sessions[i];
      const b = sessions[j];
      if (!sessionsOverlap(a, b)) continue;

      if (a._semesterName === b._semesterName && a._sectionName === b._sectionName) {
        const aBatch = String(a.batch || '').trim().toUpperCase();
        const bBatch = String(b.batch || '').trim().toUpperCase();
        const separateBatches = isLabSession(a) && isLabSession(b) && aBatch && bBatch && aBatch !== bBatch;
        if (!separateBatches) {
          issues.push({
            type: 'Batch / Section Conflict',
            detail: `${labelOf(a)} on ${a.day_of_week} ${formatTimeRange(a)}: ${a.subject_code} (${aBatch || 'Theory'}) overlaps ${b.subject_code} (${bBatch || 'Theory'})`,
          });
        }
      }

      // 2. Faculty clashes (including co-teachers)
      const aFac = [a.teacher, a.secondary_teacher].filter(Boolean);
      const bFac = [b.teacher, b.secondary_teacher].filter(Boolean);
      const sharedFac = aFac.filter((f) => bFac.includes(f));
      sharedFac.forEach((fac) => {
        issues.push({
          type: 'Faculty Conflict',
          detail: `${fac} double-booked on ${a.day_of_week} ${formatTimeRange(a)}: ${labelOf(a)} ${a.subject_code}${a.batch ? ` (${a.batch})` : ''} vs ${labelOf(b)} ${b.subject_code}${b.batch ? ` (${b.batch})` : ''}`,
        });
      });

      // 3. Theory classroom clashes
      if (!isLabSession(a) && !isLabSession(b) && a.room && b.room && a.room === b.room) {
        issues.push({
          type: 'Theory Classroom Overlap',
          detail: `Classroom ${a.room} double-booked on ${a.day_of_week} ${formatTimeRange(a)}: ${labelOf(a)} ${a.subject_code} vs ${labelOf(b)} ${b.subject_code}`,
        });
      }
    }
  }

  // 4. Lab duration / batch checks
  sessions.filter(isLabSession).forEach((s) => {
    const startM = toMinutes(s.start_time);
    const endM = toMinutes(s.end_time);
    if (startM != null && endM != null && endM - startM < 110) {
      issues.push({
        type: 'Lab Duration Issue',
        detail: `${labelOf(s)} ${s.subject_code} (${s.batch || 'No batch'}) on ${s.day_of_week} is less than 2 hours (${formatTimeRange(s)})`,
      });
    }
    if (!String(s.batch || '').trim()) {
      issues.push({
        type: 'Missing Lab Batch',
        detail: `${labelOf(s)} ${s.subject_code} on ${s.day_of_week} ${formatTimeRange(s)} has no batch assigned`,
      });
    }
  });

  return issues;
};

const buildSheetHeaderRows = (sheet, section, metadata) => {
  const institutionName = metadata.institutionName || 'Institution';
  const generatedOn = metadata.generatedOn || formatDateLabel(new Date());
  const titleRow = [`${institutionName} Timetable`];
  const subtitleRow = [`Department: ${section.departmentName}`];
  const detailsRow = [
    `Semester: ${section.semesterName} | Section: ${section.sectionName} | Generated: ${generatedOn}`,
  ];

  sheet.addRow(titleRow);
  sheet.mergeCells(1, 1, 1, section.timelineColumns.length + 1);
  sheet.getCell(1, 1).font = { bold: true, size: 14 };
  sheet.getCell(1, 1).alignment = { horizontal: 'center', vertical: 'middle' };

  sheet.addRow(subtitleRow);
  sheet.mergeCells(2, 1, 2, section.timelineColumns.length + 1);
  sheet.getCell(2, 1).font = { bold: true, size: 11 };
  sheet.getCell(2, 1).alignment = { horizontal: 'left', vertical: 'middle' };

  sheet.addRow(detailsRow);
  sheet.mergeCells(3, 1, 3, section.timelineColumns.length + 1);
  sheet.getCell(3, 1).font = { italic: true, size: 10 };
  sheet.getCell(3, 1).alignment = { horizontal: 'left', vertical: 'middle' };

  sheet.addRow([]);
};

const buildTableHeader = (sheet, section) => {
  const headerRow = ['Day / Time', ...section.timelineColumns.map((column) => {
    if (column.type === 'break') {
      return `${column.label} (${column.startTime} - ${column.endTime})`;
    }
    return column.label;
  })];

  const row = sheet.addRow(headerRow);
  row.eachCell((cell) => {
    cell.font = { bold: true };
    cell.alignment = { horizontal: 'center', vertical: 'middle', wrapText: true };
    cell.fill = {
      type: 'pattern',
      pattern: 'solid',
      fgColor: { argb: 'FFDBEAFE' },
    };
    cell.border = {
      top: { style: 'thin' },
      left: { style: 'thin' },
      bottom: { style: 'thin' },
      right: { style: 'thin' },
    };
  });
};

const createExcelWorksheet = (workbook, section, metadata) => {
  const sheetName = safeSheetName(`${section.departmentName}-${section.semesterName}-${section.sectionName}`, 'Timetable');
  const sheet = workbook.addWorksheet(sheetName, {
    views: [{ state: 'frozen', xSplit: 1, ySplit: 4 }],
  });

  const columns = [
    { width: 18 },
    ...section.timelineColumns.map(() => ({ width: 22 })),
  ];
  sheet.columns = columns;
  sheet.properties.defaultRowHeight = 26;
  sheet.pageSetup.orientation = 'landscape';
  sheet.pageSetup.fitToWidth = 1;

  buildSheetHeaderRows(sheet, section, metadata);
  buildTableHeader(sheet, section);

  section.grid.forEach((dayRow) => {
    const rowIndex = sheet.lastRow.number + 1;
    sheet.getCell(rowIndex, 1).value = dayRow.day;
    sheet.getCell(rowIndex, 1).alignment = { horizontal: 'left', vertical: 'top' };

    let skipUntilIndex = -1;

    dayRow.cells.forEach((cellSessions, columnIndex) => {
      if (columnIndex <= skipUntilIndex) {
        return;
      }

      const targetCell = sheet.getCell(rowIndex, columnIndex + 2);
      const columnDefinition = section.timelineColumns[columnIndex];

      if (columnDefinition.type === 'break') {
        targetCell.value = `${columnDefinition.label}\n${columnDefinition.startTime} - ${columnDefinition.endTime}`;
        targetCell.alignment = { horizontal: 'center', vertical: 'middle', wrapText: true };
        targetCell.fill = {
          type: 'pattern',
          pattern: 'solid',
          fgColor: { argb: 'FFE2E8F0' },
        };
        targetCell.font = { italic: true };
        targetCell.border = {
          top: { style: 'thin' },
          left: { style: 'thin' },
          bottom: { style: 'thin' },
          right: { style: 'thin' },
        };
        return;
      }

      if (!cellSessions || cellSessions.length === 0) {
        targetCell.value = '-';
        targetCell.alignment = { horizontal: 'center', vertical: 'middle' };
        targetCell.font = { color: { argb: 'FF64748B' } };
        targetCell.border = {
          top: { style: 'thin' },
          left: { style: 'thin' },
          bottom: { style: 'thin' },
          right: { style: 'thin' },
        };
        return;
      }

      targetCell.value = getExcelTimetableCellValue(cellSessions);
      targetCell.alignment = { horizontal: 'left', vertical: 'top', wrapText: true };
      targetCell.border = {
        top: { style: 'thin' },
        left: { style: 'thin' },
        bottom: { style: 'thin' },
        right: { style: 'thin' },
      };

      const sessionSpan = getSessionSpan(cellSessions);
      if (sessionSpan > 1) {
        const mergeEnd = Math.min(section.timelineColumns.length + 1, columnIndex + sessionSpan + 1);
        sheet.mergeCells(rowIndex, columnIndex + 2, rowIndex, mergeEnd);
        skipUntilIndex = columnIndex + sessionSpan - 1;
      }
    });
  });

  try {
    const colCount = sheet.columnCount || sheet.columns.length;
    for (let ci = 1; ci <= colCount; ci += 1) {
      let maxLen = 0;
      sheet.eachRow((row) => {
        const cell = row.getCell(ci);
        if (cell && cell.value) {
          const text = (typeof cell.value === 'string') ? cell.value : (cell.value.richText ? cell.value.richText.map((t) => t.text).join('') : String(cell.value));
          maxLen = Math.max(maxLen, (text || '').toString().length);
        }
      });
      const width = Math.min(48, Math.max(14, Math.ceil(maxLen * 0.85)));
      try { sheet.getColumn(ci).width = width; } catch (e) { /* ignore */ }
    }
  } catch (e) {
    // ignore autosize errors
  }
};

const createSubjectWiseLabExcelSheet = (workbook, labGroups) => {
  if (!labGroups.length) return;
  const sheet = workbook.addWorksheet('Subject-Wise Labs');
  sheet.columns = [
    { width: 22 },
    { width: 16 },
    { width: 18 },
    { width: 42 },
    { width: 18 },
  ];

  sheet.addRow(['Subject-Wise Laboratory & Practical Timetable']);
  sheet.mergeCells(1, 1, 1, 5);
  sheet.getCell(1, 1).font = { bold: true, size: 14 };
  sheet.addRow([]);

  labGroups.forEach((group) => {
    const hRow = sheet.addRow([group.heading]);
    sheet.mergeCells(hRow.number, 1, hRow.number, 5);
    hRow.getCell(1).font = { bold: true, size: 12, color: { argb: 'FF1E3A8A' } };

    const head = sheet.addRow(['Batch', 'Day', 'Time', 'Faculty', 'Laboratory']);
    head.eachCell((cell) => {
      cell.font = { bold: true, color: { argb: 'FFFFFFFF' } };
      cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FF2563EB' } };
      cell.border = { top: { style: 'thin' }, left: { style: 'thin' }, bottom: { style: 'thin' }, right: { style: 'thin' } };
    });

    group.rows.forEach((s) => {
      const batchLabel = s.batch
        ? `${s.batch}${s._sectionName ? ` (${s._sectionName})` : ''}`
        : (s._sectionName || '-');
      const r = sheet.addRow([
        batchLabel,
        s.day_of_week || '-',
        formatTimeRange(s),
        formatFacultyNames(s),
        s.room || s.room_number || s.lab_room || '-',
      ]);
      r.eachCell((cell) => {
        cell.border = { top: { style: 'thin' }, left: { style: 'thin' }, bottom: { style: 'thin' }, right: { style: 'thin' } };
      });
    });

    sheet.addRow([]);
  });
};

const createValidationExcelSheet = (workbook, issues) => {
  const sheet = workbook.addWorksheet('Allocation Validation');
  sheet.columns = [{ width: 28 }, { width: 85 }];
  sheet.addRow(['Allocation Validation Report']);
  sheet.mergeCells(1, 1, 1, 2);
  sheet.getCell(1, 1).font = { bold: true, size: 14 };
  sheet.addRow([]);
  const head = sheet.addRow(['Issue Type', 'Details']);
  head.eachCell((cell) => {
    cell.font = { bold: true, color: { argb: 'FFFFFFFF' } };
    cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FF1E3A8A' } };
  });
  if (issues.length === 0) {
    sheet.addRow(['Valid', 'No scheduling conflicts, overlapping rooms, or missing batch allocations detected.']);
  } else {
    issues.forEach((issue) => sheet.addRow([issue.type, issue.detail]));
  }
};

export const createPdfDocument = (sections, metadata, { includeSupplemental = true } = {}) => {
  const dateLabel = metadata.generatedOn || formatDateLabel(new Date());
  const title = `${metadata.institutionName || 'Institution'} Timetable`;
  const doc = new jsPDF({ orientation: 'landscape', unit: 'pt', format: 'a4' });

  const validSections = sections.filter((section) => {
    if (!section.grid || section.grid.length === 0) return false;
    return section.grid.some((dayRow) => (
      dayRow.cells && dayRow.cells.some((cellSessions) => cellSessions && cellSessions.length > 0)
    ));
  });

  if (validSections.length === 0) {
    throw new Error('No timetable sessions are available to include in the PDF.');
  }

  const pages = validSections.map((section) => {
    const sectionTitle = section.subjectTitle
      ? `${title} - ${section.subjectTitle} | ${section.semesterName} | All Sections`
      : `${title} - ${section.departmentName} ${section.semesterName} Section ${section.sectionName}`;
    const subtitle = `Generated: ${dateLabel}`;
    const body = [];
    const columnHeadings = ['Day / Time', ...section.timelineColumns.map((column) => (
      column.type === 'break'
        ? `${column.label}\n(${column.startTime}-${column.endTime})`
        : column.label
    ))];

    section.grid.forEach((dayRow) => {
      const row = [{ content: dayRow.day, styles: { halign: 'left', valign: 'middle', fontStyle: 'bold' } }];
      let skipUntilIndex = -1;

      dayRow.cells.forEach((cellSessions, columnIndex) => {
        if (columnIndex <= skipUntilIndex) {
          return;
        }

        const columnDefinition = section.timelineColumns[columnIndex];
        if (columnDefinition.type === 'break') {
          row.push({
            content: columnDefinition.label,
            styles: {
              halign: 'center',
              valign: 'middle',
              fontStyle: 'italic',
              fontSize: 6.5,
              fillColor: [241, 245, 249],
              textColor: [71, 85, 105],
            },
          });
          return;
        }

        if (!cellSessions || cellSessions.length === 0) {
          row.push({ content: '-', styles: { halign: 'center', valign: 'middle', textColor: 130 } });
          return;
        }

        const richLines = getTimetableCellLines(cellSessions);
        const text = richLines.map((line) => line.text).join('\n');

        const span = getSessionSpan(cellSessions);
        const hasLab = cellSessions.some(isLabSession);
        row.push({
          content: text,
          richLines,
          colSpan: span,
          styles: {
            halign: 'left',
            valign: 'top',
            fontSize: hasLab ? 6.5 : 7.0,
            fillColor: hasLab ? [239, 246, 255] : [255, 255, 255],
          },
        });

        if (span > 1) {
          skipUntilIndex = columnIndex + span - 1;
        }
      });

      body.push(row);
    });

    return {
      section,
      title: sectionTitle,
      subtitle,
      head: [columnHeadings],
      body,
    };
  });

  // 1. One compact A4 landscape page per section. Keep all five weekdays
  // together and size the nine timeline columns from the printable page width.
  pages.forEach((page, pageIndex) => {
    if (pageIndex > 0) {
      doc.addPage();
    }

    const pageWidth = doc.internal.pageSize.getWidth();
    const sideMargin = 14;
    const printableWidth = pageWidth - sideMargin * 2;
    const dayWidth = 48;
    const breakCount = page.section.timelineColumns.filter((column) => column.type === 'break').length;
    const periodCount = Math.max(1, page.section.timelineColumns.length - breakCount);
    const breakWidth = breakCount ? 38 : 0;
    const periodWidth = (printableWidth - dayWidth - breakCount * breakWidth) / periodCount;
    const columnStyles = { 0: { cellWidth: dayWidth } };
    page.section.timelineColumns.forEach((column, index) => {
      columnStyles[index + 1] = {
        cellWidth: column.type === 'break' ? breakWidth : periodWidth,
      };
    });
    const busiestCell = Math.max(
      1,
      ...page.section.grid.flatMap((dayRow) => (dayRow.cells || []).map((cell) => (cell || []).length)),
    );
    const bodyFontSize = busiestCell >= 3 ? 5.8 : busiestCell === 2 ? 6.2 : 6.7;

    autoTable(doc, {
      startY: 62,
      head: page.head,
      body: page.body,
      theme: 'grid',
      styles: {
        fontSize: bodyFontSize,
        cellPadding: 1.8,
        overflow: 'linebreak',
        valign: 'middle',
        minCellHeight: 52,
        lineColor: [203, 213, 225],
        lineWidth: 0.5,
      },
      headStyles: {
        fillColor: [37, 99, 235],
        textColor: 255,
        halign: 'center',
        valign: 'middle',
        fontSize: 6.5,
        cellPadding: 2,
      },
      columnStyles,
      margin: { left: sideMargin, right: sideMargin, top: 62, bottom: 24 },
      pageBreak: 'avoid',
      rowPageBreak: 'avoid',
      didDrawCell: (hook) => {
        const { cell, section: tableSection } = hook;
        const richLines = cell.raw && cell.raw.richLines;
        if (tableSection !== 'body' || !Array.isArray(richLines)) return;

        const padding = typeof cell.styles.cellPadding === 'number' ? cell.styles.cellPadding : 1.8;
        const inset = 0.65;
        const fill = Array.isArray(cell.styles.fillColor) ? cell.styles.fillColor : [255, 255, 255];
        doc.setFillColor(fill[0], fill[1], fill[2]);
        doc.rect(
          cell.x + inset,
          cell.y + inset,
          Math.max(0, cell.width - inset * 2),
          Math.max(0, cell.height - inset * 2),
          'F',
        );

        const fontSize = cell.styles.fontSize || bodyFontSize;
        const contentWidth = Math.max(8, cell.width - padding * 2 - inset * 2);
        const renderedLines = [];
        richLines.forEach((line) => {
          if (!line.text) {
            renderedLines.push({ blank: true });
            return;
          }
          doc.setFont('helvetica', line.bold ? 'bold' : 'normal');
          doc.setFontSize(fontSize);
          doc.splitTextToSize(line.text, contentWidth).forEach((wrappedLine) => {
            renderedLines.push({ text: wrappedLine, bold: line.bold });
          });
        });

        const lineHeight = fontSize * 1.15;
        const contentHeight = renderedLines.reduce(
          (height, line) => height + (line.blank ? lineHeight * 0.45 : lineHeight),
          0,
        );
        let y = cell.y + Math.max(padding, (cell.height - contentHeight) / 2) + fontSize * 0.82;
        renderedLines.forEach((line) => {
          if (line.blank) {
            y += lineHeight * 0.45;
            return;
          }
          doc.setFont('helvetica', line.bold ? 'bold' : 'normal');
          doc.setFontSize(fontSize);
          doc.setTextColor(15, 23, 42);
          doc.text(line.text, cell.x + padding + inset, y);
          y += lineHeight;
        });
        doc.setFont('helvetica', 'normal');
      },
      didDrawPage: () => {
        doc.setFontSize(11.5);
        doc.setTextColor(15, 23, 42);
        doc.text(page.title, sideMargin, 27);
        doc.setFontSize(7.5);
        doc.setTextColor(71, 85, 105);
        doc.text(page.subtitle, sideMargin, 42);
      },
    });
  });

  // 2. Keep the lab allocation and validation details together on a compact
  // supplemental page. The weekly timetable itself remains one page per
  // section; these details are omitted when there is nothing to report.
  const pageHeight = doc.internal.pageSize.getHeight();
  if (includeSupplemental) {
    const allSessions = collectAllSessionsFromSections(validSections);
    const labGroups = groupLabsBySubject(allSessions);
    const multiSection = validSections.length > 1;
    const issues = validateSectionAllocations(allSessions);
    let cursorY = 0;

    if (labGroups.length > 0 || issues.length > 0) {
    doc.addPage();
    doc.setFontSize(12);
    doc.setTextColor(15, 23, 42);
    doc.text('Lab Allocations & Validation', 20, 26);
    doc.setFontSize(7.5);
    doc.setTextColor(71, 85, 105);
    doc.text(`Generated: ${dateLabel}`, 20, 40);

    cursorY = 48;
    labGroups.forEach((group) => {
      const estimatedHeight = 24 + (group.rows.length + 1) * 15;
      if (cursorY + estimatedHeight > pageHeight - 30 && cursorY > 54) {
        doc.addPage();
        cursorY = 30;
      }

      doc.setFontSize(8.5);
      doc.setTextColor(30, 58, 138);
      doc.text(group.heading, 20, cursorY);

      autoTable(doc, {
        startY: cursorY + 4,
        head: [['Batch', 'Day', 'Time', 'Faculty', 'Laboratory']],
        body: group.rows.map((s) => {
          const secCtx = multiSection && s._sectionName
            ? (s._semesterName ? ` (${s._semesterName} - ${s._sectionName})` : ` (${s._sectionName})`)
            : (s._sectionName ? ` (${s._sectionName})` : '');
          const batchLabel = s.batch ? `${s.batch}${secCtx}` : (secCtx.trim() || '-');
          return [
            batchLabel,
            s.day_of_week || '-',
            formatTimeRange(s),
            formatFacultyNames(s),
            s.room || s.room_number || s.lab_room || '-',
          ];
        }),
        theme: 'grid',
        styles: {
          fontSize: 7,
          cellPadding: 2.5,
          lineColor: [203, 213, 225],
          lineWidth: 0.5,
        },
        headStyles: {
          fillColor: [37, 99, 235],
          textColor: 255,
          halign: 'left',
        },
        columnStyles: {
          0: { cellWidth: 155 },
          1: { cellWidth: 92 },
          2: { cellWidth: 100 },
          4: { cellWidth: 70 },
        },
        margin: { left: 20, right: 20, bottom: 24 },
        pageBreak: 'avoid',
        rowPageBreak: 'avoid',
      });

      cursorY = (doc.lastAutoTable?.finalY || cursorY + 50) + 8;
    });

    if (issues.length > 0) {
      const validationHeight = 42 + issues.length * 18;
      if (cursorY + validationHeight > pageHeight - 26) {
        doc.addPage();
        cursorY = 30;
      }
      doc.setFontSize(8.5);
      doc.setTextColor(15, 23, 42);
      doc.text('Allocation Validation', 20, cursorY + 8);

      autoTable(doc, {
        startY: cursorY + 12,
        head: [['Check / Issue Type', 'Details']],
        body: issues.map((item) => [item.type, item.detail]),
        theme: 'grid',
        styles: {
          fontSize: 7,
          cellPadding: 2.5,
          lineColor: [203, 213, 225],
          lineWidth: 0.5,
        },
        headStyles: {
          fillColor: [185, 28, 28],
          textColor: 255,
        },
        columnStyles: { 0: { cellWidth: 145 } },
        margin: { left: 20, right: 20, bottom: 24 },
        rowPageBreak: 'avoid',
      });
    }
    }
  }

  // AutoTable may create a page before finding room for a row. Remove any
  // page that ended up with no visible text/table content before adding page
  // numbers, so an otherwise empty trailing or intermediate page stays empty.
  const pagesWithContent = new Set();
  for (let pageNumber = 1; pageNumber <= doc.internal.getNumberOfPages(); pageNumber += 1) {
    const operations = doc.internal.pages[pageNumber] || [];
    if (operations.some((operation) => /\bTj\b|\bTJ\b/.test(String(operation)))) {
      pagesWithContent.add(pageNumber);
    }
  }
  if (pagesWithContent.size === 0) {
    throw new Error('PDF export produced no visible timetable content.');
  }
  for (let pageNumber = doc.internal.getNumberOfPages(); pageNumber >= 1; pageNumber -= 1) {
    if (!pagesWithContent.has(pageNumber)) {
      doc.deletePage(pageNumber);
    }
  }

  // Consistent page numbers across the entire document
  const totalPages = doc.internal.getNumberOfPages();
  for (let p = 1; p <= totalPages; p += 1) {
    doc.setPage(p);
    doc.setFontSize(8.5);
    doc.setTextColor(100, 116, 139);
    const footerY = pageHeight - 20;
    doc.text(`Generated: ${dateLabel}`, 28, footerY);
    doc.text(`Page ${p} / ${totalPages}`, doc.internal.pageSize.getWidth() - 80, footerY);
  }

  return doc;
};

const downloadBlob = (blob, filename) => {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.URL.revokeObjectURL(url);
};

export const exportTimetableSectionsToExcel = async (sections, metadata = {}, filenameOverride) => {
  if (!sections || sections.length === 0) {
    throw new Error('No generated timetable data available for export.');
  }

  const workbook = new ExcelJS.Workbook();
  workbook.creator = 'Academic Timetable System';
  workbook.created = new Date();

  sections.forEach((section) => {
    createExcelWorksheet(workbook, section, metadata);
  });

  const allSessions = collectAllSessionsFromSections(sections);
  createSubjectWiseLabExcelSheet(workbook, groupLabsBySubject(allSessions));
  createValidationExcelSheet(workbook, validateSectionAllocations(allSessions));

  const buffer = await workbook.xlsx.writeBuffer();
  const blob = new Blob([buffer], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  });

  const firstSection = sections[0];
  const fileName = filenameOverride || `Timetable_${sanitizeFilenameSegment(firstSection.departmentName)}_${sanitizeFilenameSegment(firstSection.semesterName)}_${formatDateForFilename(new Date())}.xlsx`;
  downloadBlob(blob, fileName);
};

export const exportTimetableSectionsToPdf = async (sections, metadata = {}, filenameOverride) => {
  if (!sections || sections.length === 0) {
    throw new Error('No generated timetable data available for export.');
  }

  const doc = createPdfDocument(sections, metadata);
  const fileName = filenameOverride || `Timetable_${sanitizeFilenameSegment(sections[0].departmentName)}_${sanitizeFilenameSegment(sections[0].semesterName)}_${formatDateForFilename(new Date())}.pdf`;
  const blob = doc.output('blob');
  downloadBlob(blob, fileName);
};

export const exportSubjectTimetableToPdf = async (sessions, metadata = {}, subject = {}, filenameOverride) => {
  if (!sessions || sessions.length === 0) {
    throw new Error('No sessions available for this subject.');
  }

  const section = buildConsolidatedSubjectSection({
    sessions,
    subjectCode: subject.code || '',
    subjectName: subject.name || subject.title || '',
    semesterName: subject.semesterName || '',
    departmentName: subject.departmentName || '',
    requiresBatch: Boolean(subject.requiresBatch || subject.isLab),
  });
  const doc = createPdfDocument([section], metadata, { includeSupplemental: false });
  const fileName = filenameOverride || `Subject_${sanitizeFilenameSegment(subject.code || subject.name || subject.title || 'Timetable')}_${formatDateForFilename(new Date())}.pdf`;
  downloadBlob(doc.output('blob'), fileName);
};
