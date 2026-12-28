import {
  buildConsolidatedSubjectSection,
  createPdfDocument,
  exportSubjectTimetableToPdf,
  exportTimetableSectionsToPdf,
  getExcelTimetableCellValue,
  getTimetableCellLines,
} from './exportTimetable';

const timelineColumns = [
  { key: '09:00', label: '09:00–10:00', startTime: '09:00', endTime: '10:00', type: 'class' },
  { key: '10:00', label: '10:00–11:00', startTime: '10:00', endTime: '11:00', type: 'class' },
  { key: 'short-break', label: 'Short Break', startTime: '11:00', endTime: '11:20', type: 'break' },
  { key: '11:20', label: '11:20–12:20', startTime: '11:20', endTime: '12:20', type: 'class' },
  { key: '12:20', label: '12:20–13:20', startTime: '12:20', endTime: '13:20', type: 'class' },
  { key: 'lunch', label: 'Lunch Break', startTime: '13:20', endTime: '14:00', type: 'break' },
  { key: '14:00', label: '14:00–15:00', startTime: '14:00', endTime: '15:00', type: 'class' },
  { key: '15:00', label: '15:00–16:00', startTime: '15:00', endTime: '16:00', type: 'class' },
  { key: '16:00', label: '16:00–17:00', startTime: '16:00', endTime: '17:00', type: 'class' },
];

const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'];

const makeSession = (day, index, code, name, options = {}) => {
  const column = timelineColumns[index];
  return {
    id: `${day}-${code}-${options.batch || 'theory'}`,
    day_of_week: day,
    start_time: column.startTime,
    end_time: options.is_lab ? timelineColumns[index + 1].endTime : column.endTime,
    subject_code: code,
    subject: name,
    teacher: options.teacher || 'Faculty Member With A Long Name',
    secondary_teacher: options.secondaryTeacher || '',
    batch: options.batch || '',
    room: options.room || '',
    is_lab: Boolean(options.is_lab),
    duration_slots: options.is_lab ? 2 : 1,
  };
};

const makeSection = (semesterName, sectionName, subjectCodes, labCodes = []) => ({
  departmentName: 'Computer Science and Engineering',
  semesterName,
  sectionName,
  timelineColumns,
  grid: days.map((day, dayIndex) => {
    const cells = timelineColumns.map(() => []);
    const theoryIndex = dayIndex % subjectCodes.length;
    cells[6].push(
      makeSession(day, 6, subjectCodes[theoryIndex], `${subjectCodes[theoryIndex]} Theory Subject`),
    );
    if (subjectCodes.length > 1) {
      const secondIndex = (theoryIndex + 1) % subjectCodes.length;
      cells[8].push(makeSession(day, 8, subjectCodes[secondIndex], `${subjectCodes[secondIndex]} Theory Subject`));
    }
    if (labCodes.length && dayIndex < labCodes.length) {
      const labIndex = dayIndex % 2 === 0 ? 0 : 3;
      const batchCount = semesterName === 'Semester 7' ? 2 : 3;
      for (let batchIndex = 0; batchIndex < batchCount; batchIndex += 1) {
        const code = labCodes[dayIndex];
        cells[labIndex].push(makeSession(day, labIndex, code, `${code} Laboratory`, {
          is_lab: true,
          batch: `B${batchIndex + 1}`,
          secondaryTeacher: batchIndex === 0 ? 'Second Faculty Member' : '',
        }));
      }
    }
    return { day, cells };
  }),
});

describe('timetable PDF export pagination', () => {
  test('does not create a blank PDF when there are no populated sections', () => {
    expect(() => createPdfDocument([], { institutionName: 'RVITM' })).toThrow(
      'No timetable sessions are available to include in the PDF.',
    );
  });

  test('timetable cells omit repeated times and bold only the subject name', () => {
    const theory = makeSession('Monday', 0, 'BCS301', 'Mathematics for CSE');
    const lab = makeSession('Monday', 0, 'BCSL706', 'IoT Laboratory', {
      is_lab: true,
      batch: 'B1',
    });
    lab.room = 'L1-10';

    const theoryLines = getTimetableCellLines([theory]);
    const labLines = getTimetableCellLines([lab]);

    expect(theoryLines.map((line) => line.text)).toEqual([
      'BCS301',
      'Mathematics for CSE',
      'Faculty Member With A Long Name',
    ]);
    expect(labLines.map((line) => line.text)).toEqual([
      'BCSL706',
      'IoT Laboratory',
      'Faculty Member With A Long Name',
      'Batch: B1',
      'Lab: L1-10',
    ]);
    expect(theoryLines.filter((line) => line.bold).map((line) => line.text)).toEqual(['Mathematics for CSE']);
    expect(labLines.filter((line) => line.bold).map((line) => line.text)).toEqual(['IoT Laboratory']);
    expect([...theoryLines, ...labLines].some((line) => /\b\d{2}:\d{2}\b/.test(line.text))).toBe(false);

    const sectionTheoryLines = getTimetableCellLines([{ ...theory, section: 'A', _showSection: true }]);
    expect(sectionTheoryLines.map((line) => line.text)).toContain('Section A');
    expect(sectionTheoryLines.map((line) => line.text).some((line) => line.startsWith('Batch:'))).toBe(false);
    const batchSpecificLines = getTimetableCellLines([{
      ...theory,
      section: 'B',
      batch: 'B2',
      _showSection: true,
    }]);
    expect(batchSpecificLines.map((line) => line.text)).toContain('Section B');
    expect(batchSpecificLines.map((line) => line.text)).toContain('Batch: B2');

    const excelRuns = getExcelTimetableCellValue([lab]).richText;
    expect(excelRuns.map((run) => run.text).join('')).toContain('Batch: B1');
    expect(excelRuns.map((run) => run.text).join('')).not.toMatch(/\b\d{2}:\d{2}\b/);
    expect(excelRuns.filter((run) => run.font?.bold).map((run) => run.text.trim())).toEqual(['IoT Laboratory']);
  });

  test.each(['Semester 3', 'Semester 5', 'Semester 7'])('%s subject PDF consolidates sections into one deduplicated weekly timetable', async (semesterName) => {
    const sessions = ['A', 'B', 'C'].map((section) => ({
      ...makeSession('Monday', 0, 'BCSL302', 'Data Structures Laboratory', {
        is_lab: true,
        batch: `${section}1`,
        teacher: `Faculty ${section}`,
        room: `Lab-${section}`,
      }),
      id: `lab-${section}`,
      section,
    }));
    sessions.push({ ...sessions[0] });

    const consolidated = buildConsolidatedSubjectSection({
      sessions,
      subjectCode: 'BCSL302',
      subjectName: 'Data Structures Laboratory',
      semesterName,
      departmentName: 'Computer Science and Engineering',
      requiresBatch: true,
    });
    const mondayCell = consolidated.grid[0].cells[0];
    const lines = getTimetableCellLines(mondayCell);

    expect(consolidated.sectionName).toBe('All Sections');
    expect(consolidated.grid).toHaveLength(5);
    expect(mondayCell).toHaveLength(3);
    expect(lines.map((line) => line.text)).toEqual(expect.arrayContaining([
      'BCSL302', 'Data Structures Laboratory', 'Section A', 'Section B', 'Section C',
      'Faculty A', 'Faculty B', 'Faculty C', 'Batch: A1', 'Batch: B1', 'Batch: C1',
      'Lab: Lab-A', 'Lab: Lab-B', 'Lab: Lab-C',
    ]));
    const subjectPdf = createPdfDocument([consolidated], { institutionName: 'RVITM' }, { includeSupplemental: false });
    const pdfTextOperations = (subjectPdf.internal.pages[1] || []).join(' ');
    expect(subjectPdf.internal.getNumberOfPages()).toBe(1);
    ['Section A', 'Section B', 'Section C', 'BCSL302', 'Faculty A', 'Batch: C1', 'Lab: Lab-C'].forEach((text) => {
      expect(pdfTextOperations).toContain(text);
    });

    const createObjectUrl = jest.fn(() => 'blob:subject-pdf');
    const revokeObjectUrl = jest.fn();
    const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectUrl });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectUrl });

    await exportSubjectTimetableToPdf(sessions, { institutionName: 'RVITM' }, {
      code: 'BCSL302',
      name: 'Data Structures Laboratory',
      semesterName,
      requiresBatch: true,
    }, 'Subject_BCSL302_Timetable.pdf');

    const pdfBlob = createObjectUrl.mock.calls[0][0];
    expect(pdfBlob).toBeInstanceOf(Blob);
    expect(pdfBlob.size).toBeGreaterThan(1000);
    expect(click).toHaveBeenCalledTimes(1);
    click.mockRestore();
  });

  test('consolidated lab sessions without a stored batch do not use the section name as the batch', () => {
    const consolidated = buildConsolidatedSubjectSection({
      sessions: [{
        ...makeSession('Monday', 0, 'BCSL504', 'Web Technology Laboratory', {
          is_lab: true,
          teacher: 'Faculty A',
          room: 'L1-10',
        }),
        section: 'A',
      }],
      subjectCode: 'BCSL504',
      subjectName: 'Web Technology Laboratory',
      requiresBatch: true,
    });
    const text = getTimetableCellLines(consolidated.grid[0].cells[0]).map((line) => line.text);

    expect(text).toContain('Section A');
    expect(text).toContain('Batch: Unassigned');
    expect(text).not.toContain('Batch: A');
  });

  test.each([
    ['Semester 3', makeSection('Semester 3', 'A', ['BCS301', 'BCS303', 'BCS304'], ['BCS302', 'BCS303', 'BCSL305'])],
    ['Semester 5', makeSection('Semester 5', 'B', ['BCS501', 'BCS502', 'BCS586'], ['BCSL504'])],
    ['Semester 7', makeSection('Semester 7', 'A', ['BCS701', 'BCS702', 'BCS786'], ['BCSL706', 'BCSL707'])],
  ])('%s weekly timetable stays together and produces a valid PDF', (_semester, section) => {
    const doc = createPdfDocument([section], { institutionName: 'RVITM', generatedOn: '28 Dec 2026' });
    const pdfBytes = doc.output('arraybuffer');

    expect(pdfBytes.byteLength).toBeGreaterThan(1000);
    expect(doc.internal.getNumberOfPages()).toBe(2);
    for (let pageNumber = 1; pageNumber <= doc.internal.getNumberOfPages(); pageNumber += 1) {
      const pageOperations = doc.internal.pages[pageNumber] || [];
      expect(pageOperations.some((operation) => /\bTj\b|\bTJ\b/.test(String(operation)))).toBe(true);
    }
  });

  test.each([
    ['Semester 3', makeSection('Semester 3', 'A', ['BCS301', 'BCS303', 'BCS304'], ['BCS302', 'BCSL305', 'BCS306A'])],
    ['Semester 5', makeSection('Semester 5', 'B', ['BCS501', 'BCS502', 'BCS586'], ['BCSL504'])],
    ['Semester 7', makeSection('Semester 7', 'A', ['BCS701', 'BCS702', 'BCS786'], ['BCSL706', 'BCSL707'])],
  ])('%s downloads a PDF blob through the export action', async (_semester, section) => {
    const createObjectUrl = jest.fn(() => 'blob:test-pdf');
    const revokeObjectUrl = jest.fn();
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectUrl });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectUrl });
    const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    await exportTimetableSectionsToPdf([section], { institutionName: 'RVITM', generatedOn: '28 Dec 2026' }, `${section.semesterName}.pdf`);

    expect(createObjectUrl).toHaveBeenCalledTimes(1);
    expect(createObjectUrl.mock.calls[0][0]).toBeInstanceOf(Blob);
    expect(createObjectUrl.mock.calls[0][0].size).toBeGreaterThan(1000);
    expect(click).toHaveBeenCalledTimes(1);
    expect(revokeObjectUrl).toHaveBeenCalledWith('blob:test-pdf');
    click.mockRestore();
  });
});
