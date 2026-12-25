import ExcelJS from 'exceljs';
import jsPDF from 'jspdf';
import autoTable from 'jspdf-autotable';

const generatedLabel = (value) => (
  value ? new Date(value).toLocaleString() : new Date().toLocaleString()
);

const saveBlob = (blob, filename) => {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
};

const reportLabel = (report) => {
  const timetable = report.timetable || {};
  const semester = timetable.semester || 'Semester unavailable';
  const department = report.filters?.department_name || 'All departments';
  const year = timetable.academic_year || 'Academic year unavailable';
  return `Department: ${department} | Semester: ${semester} | Academic year: ${year}`;
};

const createWorkbook = (name, report, rowsBySheet) => {
  const workbook = new ExcelJS.Workbook();
  workbook.creator = 'Ontology-Based Timetable Generator';
  workbook.created = new Date();
  Object.entries(rowsBySheet).forEach(([nameOfSheet, rows]) => {
    const sheet = workbook.addWorksheet(nameOfSheet.slice(0, 31));
    sheet.addRow([name]);
    sheet.mergeCells(1, 1, 1, Math.max(1, rows[0]?.length || 1));
    sheet.getCell(1, 1).font = { bold: true, size: 15, color: { argb: 'FF1E3A8A' } };
    sheet.addRow([reportLabel(report)]);
    sheet.addRow([`Generated: ${generatedLabel(report.generated_at)}`]);
    sheet.addRow([]);
    rows.forEach((row) => sheet.addRow(row));
    const header = sheet.getRow(5);
    header.font = { bold: true, color: { argb: 'FFFFFFFF' } };
    header.fill = {
      type: 'pattern',
      pattern: 'solid',
      fgColor: { argb: 'FF2563EB' },
    };
    sheet.views = [{ state: 'frozen', ySplit: 5 }];
    sheet.columns.forEach((column) => {
      let maxLength = 12;
      column.eachCell?.({ includeEmpty: false }, (cell) => {
        maxLength = Math.max(maxLength, String(cell.value ?? '').length + 2);
      });
      column.width = Math.min(maxLength, 48);
    });
  });
  return workbook.xlsx.writeBuffer().then((data) => {
    saveBlob(
      new Blob([data], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }),
      `${name.toLowerCase().replace(/[^a-z0-9]+/g, '-')}.xlsx`,
    );
  });
};

export async function exportFacultyWorkloadExcel(report) {
  const facultyRows = (report.faculty || []).map((item) => [
    item.faculty_name,
    item.designation || 'Faculty',
    item.department || '-',
    item.maximum_hours_per_week ?? '-',
    item.theory_hours,
    item.lab_hours,
    item.project_hours ?? 0,
    item.actual_hours_per_week,
    item.theory_sessions,
    item.lab_sessions,
    item.project_sessions ?? 0,
    item.teaching_periods,
    item.sections_handled,
    item.subjects_handled,
    item.working_days,
    item.maximum_sessions_in_one_day,
    item.availability_status || 'Availability data not provided',
    item.workload_status,
    item.workload_calculation || '',
  ]);
  const sessions = (report.faculty || []).flatMap((faculty) => (
    (faculty.daily_timetable || []).map((item) => [
      faculty.faculty_name,
      item.day,
      item.start_time,
      item.end_time,
      item.subject_code,
      item.subject,
      item.section,
      item.is_lab ? '' : (item.room || ''),
      item.is_lab ? 'Lab' : 'Theory',
      item.batch || '',
    ])
  ));
  const violations = (report.faculty || []).flatMap((faculty) => (
    (faculty.violations || []).map((item) => [
      item.id,
      item.constraint,
      item.category,
      faculty.faculty_name,
      item.subject_code,
      item.subject,
      item.section,
      item.room,
      item.day,
      item.time_slot,
      item.explanation,
      item.recommended_correction,
    ])
  ));
  const summary = report.summary || {};
  return createWorkbook('Faculty Workload Report', report, {
    Overview: [
      ['Metric', 'Value'],
      ['Faculty count', summary.faculty_count ?? 0],
      ['Expected teaching hours/week', summary.expected_hours ?? 'Unavailable'],
      ['Actual teaching hours/week', summary.actual_hours ?? 0],
      ['Workload difference (Expected - Actual)', summary.workload_difference ?? 'Unavailable'],
      ['Underloaded faculty', summary.underloaded ?? 0],
      ['Optimal faculty', summary.optimal ?? 0],
      ['Overloaded faculty', summary.overloaded ?? 0],
    ],
    'Faculty Workload': [
      ['Faculty Name', 'Designation', 'Department', 'Limit h/w',
        'Theory Hours', 'Lab Hours', 'Project / Other Hours', 'Total Weekly Hours',
        'Theory sessions', 'Lab sessions', 'Project sessions', 'Teaching periods',
        'Sections', 'Subjects', 'Working days', 'Max sessions/day',
        'Availability Status', 'Workload Status', 'Workload Calculation'],
      ...facultyRows,
    ],
    'Daily Timetable': [
      ['Faculty', 'Day', 'Start', 'End', 'Subject code', 'Subject', 'Section', 'Room',
        'Session type', 'Batch'],
      ...sessions,
    ],
    Violations: [
      ['Violation ID', 'Constraint', 'Category', 'Faculty', 'Subject code', 'Subject',
        'Section', 'Room', 'Day', 'Time', 'Explanation', 'Recommended correction'],
      ...violations,
    ],
  });
}

export async function exportTimetableAccuracyExcel(report) {
  const summary = report.summary || {};
  return createWorkbook('Timetable Quality Report', report, {
    Summary: [
      ['Metric', 'Value'],
      ['Validation status', summary.validation_status || 'INCOMPLETE'],
      ['Scheduled sessions', summary.total_scheduled_sessions ?? 0],
      ['Theory sessions', summary.total_theory_sessions ?? 0],
      ['Lab sessions', summary.total_lab_sessions ?? 0],
      ['Teaching hours', summary.total_teaching_hours ?? 0],
      ['Hard checks', summary.total_hard_checks ?? 0],
      ['Hard checks passed', summary.passed_hard_checks ?? 0],
      ['Hard checks failed', summary.failed_hard_checks ?? 0],
      ['Hard compliance (%)', summary.hard_compliance_pct ?? 'N/A'],
      ['Soft satisfaction (%)', summary.soft_satisfaction_pct ?? 'N/A'],
      ['Overall timetable quality score (%)', summary.overall_quality_score ?? 'N/A'],
      ['Score formula', summary.score_formula || 'Not calculated'],
    ],
    'Constraint Checks': [
      ['Constraint', 'Category', 'Total checks', 'Passed', 'Failed', 'Satisfaction (%)', 'Status'],
      ...(report.constraint_checks || []).map((item) => [
        item.constraint, item.category, item.total_checks, item.passed, item.failed,
        item.satisfaction_pct ?? 'N/A', item.status,
      ]),
    ],
    Violations: [
      ['Violation ID', 'Constraint', 'Category', 'Faculty', 'Subject code', 'Subject',
        'Section', 'Room', 'Day', 'Time', 'Explanation', 'Recommended correction'],
      ...(report.violations || []).map((item) => [
        item.id, item.constraint, item.category, item.faculty, item.subject_code, item.subject,
        item.section, item.room, item.day, item.time_slot, item.explanation,
        item.recommended_correction,
      ]),
    ],
  });
}

const addPdfTitle = (doc, title, report) => {
  doc.setFontSize(16);
  doc.text(title, 40, 42);
  doc.setFontSize(9);
  doc.text(reportLabel(report), 40, 60);
  doc.text(`Generated: ${generatedLabel(report.generated_at)}`, 40, 74);
};

export function exportReportPdf(report, type) {
  const doc = new jsPDF({ orientation: 'landscape', unit: 'pt', format: 'a4' });
  const isWorkload = type === 'workload';
  addPdfTitle(doc, isWorkload ? 'Faculty Workload Report' : 'Timetable Quality Report', report);
  let finalY = 92;

  if (isWorkload) {
    const summary = report.summary || {};
    autoTable(doc, {
      startY: finalY,
      head: [['Metric', 'Value']],
      body: [
        ['Faculty in report', summary.faculty_count ?? 0],
        ['Expected teaching hours/week', summary.expected_hours ?? 'Unavailable'],
        ['Actual teaching hours/week', summary.actual_hours ?? 0],
        ['Underloaded / optimal / overloaded', `${summary.underloaded ?? 0} / ${summary.optimal ?? 0} / ${summary.overloaded ?? 0}`],
      ],
      styles: { fontSize: 8 },
      headStyles: { fillColor: [37, 99, 235] },
    });
    finalY = doc.lastAutoTable?.finalY || finalY;
    autoTable(doc, {
      startY: finalY + 12,
      head: [[
        'Faculty Name', 'Theory Hours', 'Lab Hours', 'Project / Other Hours',
        'Total Weekly Hours', 'Availability Status', 'Workload Status',
      ]],
      body: (report.faculty || []).map((item) => [
        item.faculty_name,
        item.theory_hours ?? 0,
        item.lab_hours ?? 0,
        item.project_hours ?? 0,
        item.actual_hours_per_week ?? 0,
        item.availability_status || 'Availability data not provided',
        item.workload_status,
      ]),
      styles: { fontSize: 7.5 },
      headStyles: { fillColor: [37, 99, 235] },
    });
    finalY = doc.lastAutoTable?.finalY || finalY;
    const sessionRows = (report.faculty || []).flatMap((faculty) => (
      (faculty.daily_timetable || []).map((item) => [
        faculty.faculty_name, item.day, `${item.start_time} - ${item.end_time}`,
        item.subject_code || '', item.subject || '', item.section || '',
        item.is_lab ? '' : (item.room || ''),
        item.is_lab ? `Lab ${item.batch || ''}` : 'Theory',
      ])
    ));
    if (sessionRows.length) {
      doc.addPage();
      doc.setFontSize(13);
      doc.text('Faculty Timetables', 40, 42);
      autoTable(doc, {
        startY: 54,
        head: [['Faculty', 'Day', 'Time', 'Subject code', 'Subject', 'Section', 'Room', 'Type']],
        body: sessionRows,
        styles: { fontSize: 8 },
      });
    }
  } else {
    const summary = report.summary || {};
    autoTable(doc, {
      startY: finalY,
      head: [['Metric', 'Value']],
      body: [
        ['Validation status', summary.validation_status || 'INCOMPLETE'],
        ['Scheduled / theory / lab sessions', `${summary.total_scheduled_sessions ?? 0} / ${summary.total_theory_sessions ?? 0} / ${summary.total_lab_sessions ?? 0}`],
        ['Teaching hours', summary.total_teaching_hours ?? 0],
        ['Hard checks passed / total / failed', `${summary.passed_hard_checks ?? 0} / ${summary.total_hard_checks ?? 0} / ${summary.failed_hard_checks ?? 0}`],
        ['Hard constraint compliance (%)', summary.hard_compliance_pct ?? 'N/A'],
        ['Soft constraint satisfaction (%)', summary.soft_satisfaction_pct ?? 'N/A'],
        ['Overall timetable quality score (%)', summary.overall_quality_score ?? 'N/A'],
        ['Score formula', summary.score_formula || 'Not calculated'],
      ],
      styles: { fontSize: 8 },
      headStyles: { fillColor: [37, 99, 235] },
    });
    finalY = doc.lastAutoTable?.finalY || finalY;
    autoTable(doc, {
      startY: finalY + 18,
      head: [['Constraint', 'Category', 'Checks', 'Passed', 'Failed', 'Satisfaction (%)', 'Status']],
      body: (report.constraint_checks || []).map((item) => [
        item.constraint, item.category, item.total_checks, item.passed, item.failed,
        item.satisfaction_pct ?? 'N/A', item.status,
      ]),
      styles: { fontSize: 8 },
      headStyles: { fillColor: [37, 99, 235] },
    });
    doc.addPage();
    doc.setFontSize(13);
    doc.text('Violation Details', 40, 42);
    autoTable(doc, {
      startY: 54,
      head: [['ID', 'Constraint', 'Faculty', 'Subject / section', 'Room', 'Day / time', 'Explanation', 'Recommended correction']],
      body: (report.violations || []).map((item) => [
        item.id,
        item.constraint,
        item.faculty || '',
        [item.subject_code, item.subject, item.section].filter(Boolean).join(' / '),
        item.room || '',
        [item.day, item.time_slot].filter(Boolean).join(' '),
        item.explanation,
        item.recommended_correction,
      ]),
      styles: { fontSize: 7, cellWidth: 'wrap' },
    });
  }

  doc.save(`${isWorkload ? 'faculty-workload' : 'timetable-quality'}-report.pdf`);
}

export async function exportSingleFacultyPdf(faculty, report = {}) {
  if (!faculty) return;
  const doc = new jsPDF({ orientation: 'portrait', unit: 'pt', format: 'a4' });

  doc.setFontSize(16);
  doc.setTextColor(30, 58, 138);
  doc.text(`Faculty Workload Report: ${faculty.faculty_name || 'Faculty'}`, 40, 42);

  doc.setFontSize(9);
  doc.setTextColor(71, 85, 105);
  const semesterLabel = report?.timetable?.semester || 'All Semesters';
  doc.text(
    `Faculty ID: ${faculty.employee_id || '-'} | Designation: ${faculty.designation || 'Faculty'} | Department: ${faculty.department || '-'} | Semester: ${semesterLabel}`,
    40,
    58,
  );
  doc.text(`Generated: ${generatedLabel(report?.generated_at)}`, 40, 72);

  // Profile & Workload Summary
  autoTable(doc, {
    startY: 88,
    head: [['Metric', 'Value', 'Metric', 'Value']],
    body: [
      ['Faculty Name', faculty.faculty_name || '-', 'Faculty ID', faculty.employee_id || '-'],
      ['Designation', faculty.designation || 'Faculty', 'Department', faculty.department || '-'],
      ['Workload Status', faculty.workload_status || '-', 'Max Weekly Hours', faculty.maximum_hours_per_week ?? '-'],
      ['Availability Status', faculty.availability_status || 'Availability data not provided', 'Project / Other Hours', `${faculty.project_sessions ?? 0} (${faculty.project_hours ?? 0}h)`],
      ['Theory Sessions / Hours', `${faculty.theory_sessions ?? 0} (${faculty.theory_hours ?? 0}h)`, 'Lab Sessions / Hours', `${faculty.lab_sessions ?? 0} (${faculty.lab_hours ?? 0}h)`],
      ['Total Weekly Hours', faculty.actual_hours_per_week ?? 0, 'Total Teaching Periods', faculty.teaching_periods ?? 0],
      ['Sections / Batches', `${(faculty.assigned_sections || []).map((s) => s.name).join(', ') || '-'} ${(faculty.assigned_batches || []).length ? `(${faculty.assigned_batches.join(', ')})` : ''}`, 'Calculation', faculty.workload_calculation || '-'],
    ],
    styles: { fontSize: 8 },
    headStyles: { fillColor: [37, 99, 235] },
  });

  let nextY = (doc.lastAutoTable?.finalY || 180) + 16;

  // Assigned Subjects
  doc.setFontSize(11);
  doc.setTextColor(15, 23, 42);
  doc.text('Assigned Subjects', 40, nextY);
  autoTable(doc, {
    startY: nextY + 8,
    head: [['Subject Code', 'Subject Name']],
    body: (faculty.assigned_subjects || []).length
      ? faculty.assigned_subjects.map((s) => [s.code || '-', s.name || '-'])
      : [['-', 'No subjects assigned']],
    styles: { fontSize: 8 },
    headStyles: { fillColor: [124, 58, 237] },
  });

  nextY = (doc.lastAutoTable?.finalY || nextY + 40) + 16;

  // Weekly Timetable
  doc.setFontSize(11);
  doc.text('Complete Weekly Timetable & Allocations', 40, nextY);
  autoTable(doc, {
    startY: nextY + 8,
    head: [['Day', 'Time', 'Subject', 'Section', 'Room', 'Type / Batch']],
    body: (faculty.daily_timetable || []).length
      ? faculty.daily_timetable.map((item) => [
          item.day || '-',
          `${item.start_time || ''} - ${item.end_time || ''}`,
          `${item.subject_code || ''} ${item.subject || ''}`.trim() || '-',
          item.section || '-',
          item.is_lab ? '-' : (item.room || '-'),
          item.is_lab ? `Lab (${item.batch || '-'})` : 'Theory',
        ])
      : [['-', '-', 'No sessions scheduled', '-', '-', '-']],
    styles: { fontSize: 8 },
    headStyles: { fillColor: [15, 118, 110] },
  });

  nextY = (doc.lastAutoTable?.finalY || nextY + 40) + 16;

  // Violations
  if ((faculty.violations || []).length > 0) {
    if (nextY > 700) {
      doc.addPage();
      nextY = 42;
    }
    doc.setFontSize(11);
    doc.setTextColor(185, 28, 28);
    doc.text(`Detected Violations (${faculty.violations.length})`, 40, nextY);
    autoTable(doc, {
      startY: nextY + 8,
      head: [['Constraint', 'Day / Time', 'Explanation', 'Recommended Correction']],
      body: faculty.violations.map((v) => [
        v.constraint || '-',
        [v.day, v.time_slot].filter(Boolean).join(' ') || '-',
        v.explanation || '-',
        v.recommended_correction || '-',
      ]),
      styles: { fontSize: 7.5, cellWidth: 'wrap' },
      headStyles: { fillColor: [220, 38, 38] },
    });
  }

  const safeName = String(faculty.faculty_name || 'faculty')
    .replace(/[^a-zA-Z0-9_-]+/g, '_')
    .replace(/^_+|_+$/g, '');
  doc.save(`${safeName || 'faculty'}_workload_report.pdf`);
}
