import React, { useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  PolarAngleAxis,
  RadialBar,
  RadialBarChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { FiDownload, FiFileText, FiRefreshCw } from 'react-icons/fi';

import { apiFetch } from '../lib/api';
import {
  exportFacultyWorkloadExcel,
  exportReportPdf,
  exportTimetableAccuracyExcel,
} from '../lib/exportReports';

const CHART_COLORS = ['#2563eb', '#7c3aed', '#0f766e', '#f59e0b', '#dc2626', '#0891b2'];
const STATUS_COLORS = {
  Underloaded: '#f59e0b',
  Optimal: '#16a34a',
  Overloaded: '#dc2626',
  Unavailable: '#94a3b8',
};

const formatNumber = (value, digits = 1) => (
  value == null || Number.isNaN(Number(value)) ? 'N/A' : Number(value).toFixed(digits)
);

const preferredTimetable = (items) => (
  items.find((item) => item.is_active) || items[0] || null
);

const matchesSelection = (timetable, filters) => (
  (!filters.semester_id || timetable.semester_id === filters.semester_id)
  && (!filters.academic_year || timetable.academic_year === filters.academic_year)
  && (!filters.department_id
    || (timetable.department_ids || []).includes(filters.department_id))
);

const ReportCard = ({ label, value, detail, tone = 'blue' }) => (
  <article className={`report-summary-card ${tone}`}>
    <span>{label}</span>
    <strong>{value}</strong>
    {detail ? <small>{detail}</small> : null}
  </article>
);

const ChartPanel = ({ title, subtitle, children }) => (
  <section className="report-panel">
    <div className="report-panel-heading">
      <h3>{title}</h3>
      {subtitle ? <p>{subtitle}</p> : null}
    </div>
    {children}
  </section>
);

const EmptyChart = ({ message = 'No timetable data is available for this chart.' }) => (
  <div className="report-chart-empty">{message}</div>
);

function WorkloadReport({ report, selectedFacultyId, onSelectFaculty }) {
  const rows = report?.faculty || [];
  const selectedFaculty = rows.find((row) => row.faculty_id === selectedFacultyId);
  const workloadChart = rows.map((row) => ({
    name: row.faculty_name,
    Expected: row.expected_hours_per_week,
    Actual: row.actual_hours_per_week,
  }));
  const distribution = rows
    .filter((row) => row.actual_hours_per_week > 0)
    .map((row) => ({ name: row.faculty_name, value: row.actual_hours_per_week }));
  const theoryLab = rows.filter((row) => row.theory_hours || row.lab_hours).map((row) => ({
    name: row.faculty_name,
    Theory: row.theory_hours,
    Lab: row.lab_hours,
  }));
  const statusData = Object.entries(report?.workload_status_distribution || {}).map(([name, value]) => ({
    name,
    value,
  }));

  return (
    <>
      <div className="report-summary-grid">
        <ReportCard label="Faculty in report" value={report?.summary?.faculty_count ?? 0} />
        <ReportCard label="Expected teaching hours" value={formatNumber(report?.summary?.expected_hours)} detail="Hours/week" tone="purple" />
        <ReportCard label="Underloaded" value={report?.summary?.underloaded ?? 0} tone="amber" />
        <ReportCard label="Optimal" value={report?.summary?.optimal ?? 0} tone="green" />
        <ReportCard label="Overloaded" value={report?.summary?.overloaded ?? 0} tone="red" />
        <ReportCard label="Assigned teaching hours" value={formatNumber(report?.summary?.actual_hours)} detail="Faculty hours/week" tone="purple" />
      </div>

      <div className="report-chart-grid">
        <ChartPanel title="Expected vs actual workload" subtitle="Hours per week for every faculty member">
          {workloadChart.length ? (
            <div className="report-chart-scroll">
              <ResponsiveContainer width="100%" height={Math.max(270, workloadChart.length * 30)}>
                <BarChart data={workloadChart} layout="vertical" margin={{ top: 8, right: 18, bottom: 8, left: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis type="number" allowDecimals={false} />
                  <YAxis type="category" dataKey="name" width={120} />
                  <Tooltip />
                  <Legend />
                  <Bar dataKey="Expected" fill="#7c3aed" radius={[0, 4, 4, 0]} />
                  <Bar dataKey="Actual" fill="#2563eb" radius={[0, 4, 4, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : <EmptyChart />}
        </ChartPanel>
        <ChartPanel title="Faculty workload distribution" subtitle="Actual scheduled hours per week">
          {distribution.length ? (
            <ResponsiveContainer width="100%" height={290}>
              <PieChart>
                <Pie data={distribution} dataKey="value" nameKey="name" outerRadius={100}>
                  {distribution.map((item, index) => (
                    <Cell key={item.name} fill={CHART_COLORS[index % CHART_COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip />
              </PieChart>
            </ResponsiveContainer>
          ) : <EmptyChart />}
        </ChartPanel>
        <ChartPanel title="Theory vs laboratory hours" subtitle="Hours/week by faculty">
          {theoryLab.length ? (
            <div className="report-chart-scroll">
              <ResponsiveContainer width="100%" height={Math.max(270, theoryLab.length * 30)}>
                <BarChart data={theoryLab} layout="vertical" margin={{ top: 8, right: 18, bottom: 8, left: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis type="number" />
                  <YAxis type="category" dataKey="name" width={120} />
                  <Tooltip />
                  <Legend />
                  <Bar dataKey="Theory" stackId="hours" fill="#0891b2" />
                  <Bar dataKey="Lab" stackId="hours" fill="#f59e0b" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : <EmptyChart />}
        </ChartPanel>
        <ChartPanel title="Workload status distribution" subtitle="Compared with expected workload and configured limits">
          {statusData.some((item) => item.value > 0) ? (
            <ResponsiveContainer width="100%" height={290}>
              <PieChart>
                <Pie data={statusData} dataKey="value" nameKey="name" outerRadius={100} label>
                  {statusData.map((item) => (
                    <Cell key={item.name} fill={STATUS_COLORS[item.name] || '#94a3b8'} />
                  ))}
                </Pie>
                <Tooltip />
                <Legend />
              </PieChart>
            </ResponsiveContainer>
          ) : <EmptyChart message="No comparable faculty workloads are available." />}
        </ChartPanel>
      </div>

      <section className="report-panel report-table-panel">
        <div className="report-panel-heading">
          <h3>Faculty workload comparison</h3>
          <p>Choose a faculty member to view their timetable, allocations, and detected violations.</p>
        </div>
        <div className="report-table-scroll">
          <table className="report-table">
            <thead>
              <tr>
                <th>Faculty</th><th>Department</th><th>Expected h/w</th><th>Max h/w</th>
                <th>Expected sessions</th><th>Actual h/w</th><th>Theory sessions</th><th>Lab sessions</th>
                <th>Teaching periods</th><th>Sections</th><th>Subjects</th><th>Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={row.faculty_id}
                  className={selectedFacultyId === row.faculty_id ? 'selected' : ''}
                  onClick={() => onSelectFaculty(row.faculty_id)}
                  tabIndex={0}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      onSelectFaculty(row.faculty_id);
                    }
                  }}
                >
                  <td>{row.faculty_name}<small>{row.designation || 'Designation unavailable'}</small></td>
                  <td>{row.department || 'Unavailable'}</td>
                  <td>{formatNumber(row.expected_hours_per_week)}</td>
                  <td>{formatNumber(row.maximum_hours_per_week)}</td>
                  <td>{row.expected_sessions_per_week ?? 'N/A'}</td>
                  <td>{formatNumber(row.actual_hours_per_week)}</td>
                  <td>{row.theory_sessions}</td><td>{row.lab_sessions}</td>
                  <td>{row.teaching_periods}</td><td>{row.sections_handled}</td>
                  <td>{row.subjects_handled}</td>
                  <td><span className={`report-status ${row.workload_status.toLowerCase()}`}>{row.workload_status}</span></td>
                </tr>
              ))}
              {!rows.length ? <tr><td colSpan="12">No faculty records are available for this selection.</td></tr> : null}
            </tbody>
          </table>
        </div>
      </section>

      {selectedFaculty ? (
        <section className="report-panel faculty-detail-panel">
          <div className="report-panel-heading">
            <h3>{selectedFaculty.faculty_name}</h3>
            <p>
              {selectedFaculty.department || 'Department unavailable'}
              {' · '}Expected {formatNumber(selectedFaculty.expected_hours_per_week)} h/week
              {' · '}Actual {formatNumber(selectedFaculty.actual_hours_per_week)} h/week
              {' · '}Status {selectedFaculty.workload_status}
            </p>
          </div>
          <div className="faculty-detail-metrics">
            <span>Theory {formatNumber(selectedFaculty.theory_hours)} h</span>
            <span>Labs {formatNumber(selectedFaculty.lab_hours)} h</span>
            <span>Remaining {formatNumber(selectedFaculty.remaining_expected_hours)} h</span>
            <span>Maximum/day {formatNumber(selectedFaculty.maximum_hours_per_day)} h</span>
            <span>Working days {selectedFaculty.working_days}</span>
            <span>Max sessions/day {selectedFaculty.maximum_sessions_in_one_day}</span>
          </div>
          <div className="faculty-detail-columns">
            <div>
              <h4>Assigned subjects</h4>
              <ul>{selectedFaculty.assigned_subjects.map((subject) => (
                <li key={subject.id}>{subject.code} · {subject.name}</li>
              ))}</ul>
              {!selectedFaculty.assigned_subjects.length ? <p>None recorded.</p> : null}
              <h4>Availability</h4>
              <p>
                {selectedFaculty.is_on_leave_during_timetable
                  ? `Marked on leave${selectedFaculty.leave_start_date ? ` from ${selectedFaculty.leave_start_date}` : ''}${selectedFaculty.leave_end_date ? ` through ${selectedFaculty.leave_end_date}` : ''}`
                  : 'No overlapping leave is recorded for this timetable'}
              </p>
              {selectedFaculty.unavailable_slots.length ? (
                <ul>{selectedFaculty.unavailable_slots.map((slot, index) => (
                  <li key={`${slot.day}-${slot.start_time}-${index}`}>
                    {slot.day} {slot.start_time}–{slot.end_time}{slot.reason ? ` · ${slot.reason}` : ''}
                  </li>
                ))}</ul>
              ) : <p>No unavailable time slots are configured.</p>}
              <h4>Assigned sections</h4>
              <ul>{selectedFaculty.assigned_sections.map((section) => (
                <li key={section.id}>{section.name}</li>
              ))}</ul>
              {!selectedFaculty.assigned_sections.length ? <p>None recorded.</p> : null}
            </div>
            <div>
              <h4>Scheduled timetable</h4>
              <div className="report-table-scroll">
                <table className="report-table">
                  <thead><tr><th>Day</th><th>Time</th><th>Subject</th><th>Section</th><th>Room</th><th>Type</th></tr></thead>
                  <tbody>
                    {selectedFaculty.daily_timetable.map((item) => (
                      <tr key={item.session_id}>
                        <td>{item.day}</td><td>{item.start_time}–{item.end_time}</td>
                        <td>{item.subject_code} · {item.subject}</td><td>{item.section}</td>
                        <td>{item.room || 'Unavailable'}</td>
                        <td>{item.is_lab ? `Lab ${item.batch || ''}` : 'Theory'}</td>
                      </tr>
                    ))}
                    {!selectedFaculty.daily_timetable.length ? (
                      <tr><td colSpan="6">No sessions are assigned in this timetable.</td></tr>
                    ) : null}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
          <h4>Scheduling violations</h4>
          {selectedFaculty.violations.length ? (
            <ul className="report-violation-list">
              {selectedFaculty.violations.map((item) => (
                <li key={item.id}><strong>{item.constraint}:</strong> {item.explanation} <span>{item.recommended_correction}</span></li>
              ))}
            </ul>
          ) : <p>No faculty-specific violations were detected.</p>}
        </section>
      ) : null}
    </>
  );
}

function AccuracyReport({ report }) {
  const summary = report?.summary || {};
  const hardBreakdown = useMemo(() => [
    { name: 'Passed', value: summary.passed_hard_checks || 0 },
    { name: 'Failed', value: summary.failed_hard_checks || 0 },
  ], [summary.failed_hard_checks, summary.passed_hard_checks]);
  const softChecks = (report?.constraint_checks || []).filter((item) => item.category === 'Soft');
  const hardChecks = (report?.constraint_checks || []).filter((item) => item.category === 'Hard');
  const violationsByCategory = (report?.violations || []).reduce((result, item) => {
    result[item.category] = (result[item.category] || 0) + 1;
    return result;
  }, {});
  const violationData = Object.entries(violationsByCategory).map(([name, value]) => ({ name, value }));

  return (
    <>
      <div className="report-status-banner">
        <strong className={`validation-state ${String(summary.validation_status || 'INCOMPLETE').toLowerCase()}`}>
          {summary.validation_status || 'INCOMPLETE'}
        </strong>
        <span>
          {summary.validation_status === 'VALID'
            ? 'All applicable hard constraint checks passed.'
            : summary.validation_status === 'INVALID'
              ? 'One or more hard constraints failed; this timetable is not valid.'
              : 'Required schedule data or checks are incomplete.'}
        </span>
      </div>
      <div className="report-summary-grid">
        <ReportCard label="Scheduled sessions" value={summary.total_scheduled_sessions ?? 0} />
        <ReportCard label="Theory sessions" value={summary.total_theory_sessions ?? 0} tone="purple" />
        <ReportCard label="Lab sessions" value={summary.total_lab_sessions ?? 0} tone="amber" />
        <ReportCard label="Teaching hours" value={formatNumber(summary.total_teaching_hours)} tone="green" />
        <ReportCard label="Hard checks failed" value={summary.failed_hard_checks ?? 0} tone="red" detail={`${summary.passed_hard_checks ?? 0} passed of ${summary.total_hard_checks ?? 0}`} />
        <ReportCard label="Hard compliance" value={summary.hard_compliance_pct == null ? 'N/A' : `${formatNumber(summary.hard_compliance_pct)}%`} />
        <ReportCard label="Soft satisfaction" value={summary.soft_satisfaction_pct == null ? 'N/A' : `${formatNumber(summary.soft_satisfaction_pct)}%`} tone="purple" />
        <ReportCard label="Overall quality score" value={summary.overall_quality_score == null ? 'N/A' : `${formatNumber(summary.overall_quality_score)}%`} tone="green" detail={summary.score_formula} />
      </div>

      <div className="report-chart-grid">
        <ChartPanel title="Hard constraint compliance" subtitle={`${summary.passed_hard_checks ?? 0} passed, ${summary.failed_hard_checks ?? 0} failed`}>
          {summary.total_hard_checks ? (
            <ResponsiveContainer width="100%" height={260}>
              <PieChart>
                <Pie data={hardBreakdown} dataKey="value" nameKey="name" outerRadius={90} label>
                  <Cell fill="#16a34a" /><Cell fill="#dc2626" />
                </Pie>
                <Tooltip />
                <Legend />
              </PieChart>
            </ResponsiveContainer>
          ) : <EmptyChart message="No applicable hard checks; compliance is N/A." />}
        </ChartPanel>
        <ChartPanel title="Soft constraint satisfaction" subtitle="Configured soft preferences only">
          {softChecks.length ? (
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={softChecks}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="constraint" angle={-20} textAnchor="end" height={65} />
                <YAxis domain={[0, 100]} />
                <Tooltip />
                <Bar dataKey="satisfaction_pct" name="Satisfied (%)" fill="#7c3aed" />
              </BarChart>
            </ResponsiveContainer>
          ) : <EmptyChart message="No configured soft constraints were applicable." />}
        </ChartPanel>
        <ChartPanel title="Constraint-wise pass/fail" subtitle="Number of checks per hard constraint">
          {hardChecks.length ? (
            <ResponsiveContainer width="100%" height={290}>
              <BarChart data={hardChecks} layout="vertical" margin={{ left: 30, right: 20 }}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis type="number" allowDecimals={false} />
                <YAxis type="category" dataKey="constraint" width={160} />
                <Tooltip />
                <Legend />
                <Bar dataKey="passed" name="Passed" stackId="checks" fill="#16a34a" />
                <Bar dataKey="failed" name="Failed" stackId="checks" fill="#dc2626" />
              </BarChart>
            </ResponsiveContainer>
          ) : <EmptyChart />}
        </ChartPanel>
        <ChartPanel title="Overall timetable quality" subtitle="Weighted hard compliance and configured soft satisfaction">
          {summary.overall_quality_score == null ? (
            <EmptyChart message="Quality score is N/A because no applicable hard checks exist." />
          ) : (
            <div className="quality-score-chart">
              <ResponsiveContainer width="100%" height={250}>
                <RadialBarChart
                  innerRadius="72%"
                  outerRadius="100%"
                  data={[{ name: 'Quality score', value: summary.overall_quality_score }]}
                  startAngle={90}
                  endAngle={-270}
                >
                  <PolarAngleAxis type="number" domain={[0, 100]} tick={false} />
                  <RadialBar dataKey="value" cornerRadius={12} fill="#2563eb" background />
                  <Tooltip />
                </RadialBarChart>
              </ResponsiveContainer>
              <strong>{formatNumber(summary.overall_quality_score)}%</strong>
            </div>
          )}
        </ChartPanel>
        <ChartPanel title="Violation distribution by category" subtitle="Count of hard and soft violations">
          {violationData.length ? (
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={violationData} margin={{ bottom: 45 }}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="name" angle={-25} textAnchor="end" height={65} />
                <YAxis allowDecimals={false} />
                <Tooltip />
                <Bar dataKey="value" name="Violations" fill="#dc2626" />
              </BarChart>
            </ResponsiveContainer>
          ) : <EmptyChart message="No violations were detected." />}
        </ChartPanel>
      </div>

      <section className="report-panel report-table-panel">
        <div className="report-panel-heading">
          <h3>Constraint validation</h3>
          <p>Only checks supported by stored data and configured ontology rules are included.</p>
        </div>
        <div className="report-table-scroll">
          <table className="report-table">
            <thead><tr><th>Constraint</th><th>Category</th><th>Total checks</th><th>Passed</th><th>Failed</th><th>Satisfaction</th><th>Status</th></tr></thead>
            <tbody>
              {(report?.constraint_checks || []).map((item) => (
                <tr key={`${item.category}-${item.constraint}`}>
                  <td>{item.constraint}</td><td>{item.category}</td><td>{item.total_checks}</td>
                  <td>{item.passed}</td><td>{item.failed}</td>
                  <td>{item.satisfaction_pct == null ? 'N/A' : `${formatNumber(item.satisfaction_pct)}%`}</td>
                  <td><span className={`report-status ${item.status.toLowerCase()}`}>{item.status}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="report-panel report-table-panel">
        <div className="report-panel-heading">
          <h3>Violation details ({report?.violations?.length || 0})</h3>
          <p>Each row identifies the affected timetable record and a corrective action.</p>
        </div>
        <div className="report-table-scroll">
          <table className="report-table">
            <thead><tr><th>Violation ID</th><th>Constraint</th><th>Category</th><th>Faculty</th><th>Subject</th><th>Section</th><th>Room</th><th>Day / time</th><th>Explanation</th><th>Recommended correction</th></tr></thead>
            <tbody>
              {(report?.violations || []).map((item) => (
                <tr key={item.id}>
                  <td>{item.id}</td><td>{item.constraint}</td><td>{item.category}</td>
                  <td>{item.faculty || '—'}</td>
                  <td>{[item.subject_code, item.subject].filter(Boolean).join(' · ') || '—'}</td>
                  <td>{item.section || '—'}</td><td>{item.room || '—'}</td>
                  <td>{[item.day, item.time_slot].filter(Boolean).join(' ') || '—'}</td>
                  <td>{item.explanation}</td><td>{item.recommended_correction}</td>
                </tr>
              ))}
              {!report?.violations?.length ? <tr><td colSpan="10">No failed validation checks.</td></tr> : null}
            </tbody>
          </table>
        </div>
      </section>
      {report?.unsupported_constraints?.length ? (
        <details className="report-panel report-limitations">
          <summary>Validation scope and unavailable source fields</summary>
          <p>{report.unsupported_constraints.join(' ')}</p>
        </details>
      ) : null}
    </>
  );
}

export default function ReportsDashboard() {
  const [options, setOptions] = useState({ departments: [], semesters: [], timetables: [] });
  const [optionsLoading, setOptionsLoading] = useState(true);
  const [reportType, setReportType] = useState('workload');
  const [filters, setFilters] = useState({
    department_id: '',
    semester_id: '',
    academic_year: '',
    timetable_id: '',
  });
  const [report, setReport] = useState(null);
  const [selectedFacultyId, setSelectedFacultyId] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    let active = true;
    apiFetch('/api/reports/options')
      .then((data) => {
        if (!active) return;
        const nextOptions = {
          departments: data.departments || [],
          semesters: data.semesters || [],
          timetables: data.timetables || [],
        };
        setOptions(nextOptions);
        const initial = preferredTimetable(nextOptions.timetables);
        if (initial) {
          setFilters({
            department_id: '',
            semester_id: initial.semester_id || '',
            academic_year: initial.academic_year || '',
            timetable_id: initial.id,
          });
        }
      })
      .catch((requestError) => {
        if (active) setError(requestError.message || 'Unable to load report filters.');
      })
      .finally(() => {
        if (active) setOptionsLoading(false);
      });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (optionsLoading || !filters.timetable_id) {
      setReport(null);
      setLoading(false);
      return undefined;
    }
    let active = true;
    const query = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value) query.set(key, value);
    });
    const endpoint = reportType === 'workload'
      ? '/api/reports/faculty-workload'
      : '/api/reports/timetable-accuracy';
    setLoading(true);
    setError('');
    apiFetch(`${endpoint}?${query.toString()}`)
      .then((data) => {
        if (!active) return;
        setReport(data);
        if (reportType === 'workload') {
          setSelectedFacultyId((current) => (
            data.faculty?.some((item) => item.faculty_id === current)
              ? current
              : ''
          ));
        }
      })
      .catch((requestError) => {
        if (active) {
          setReport(null);
          setError(requestError.message || 'Unable to generate this report.');
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [filters, optionsLoading, reportType]);

  const academicYears = useMemo(() => (
    [...new Set(options.semesters.map((item) => item.academic_year).filter(Boolean))]
      .sort((left, right) => right.localeCompare(left))
  ), [options.semesters]);

  const availableTimetables = useMemo(() => (
    options.timetables.filter((item) => matchesSelection(item, filters))
  ), [filters, options.timetables]);

  const updateFilter = (key, value) => {
    const next = { ...filters, [key]: value };
    if (key === 'timetable_id') {
      const selected = options.timetables.find((item) => item.id === value);
      if (selected) {
        next.semester_id = selected.semester_id || '';
        next.academic_year = selected.academic_year || '';
      }
    } else {
      if (key === 'academic_year') next.semester_id = '';
      if (key === 'semester_id' && value) {
        const selectedSemester = options.semesters.find((item) => item.id === value);
        next.academic_year = selectedSemester?.academic_year || '';
      }
      const nextCandidates = options.timetables.filter((item) => matchesSelection(item, next));
      const selected = nextCandidates.find((item) => item.id === next.timetable_id)
        || preferredTimetable(nextCandidates);
      next.timetable_id = selected?.id || '';
      if (selected && !next.semester_id) next.semester_id = selected.semester_id || '';
    }
    setError('');
    setFilters(next);
  };

  const exportReport = async (type) => {
    if (!report) return;
    setExporting(true);
    setError('');
    try {
      if (type === 'excel') {
        if (reportType === 'workload') await exportFacultyWorkloadExcel(report);
        else await exportTimetableAccuracyExcel(report);
      } else {
        exportReportPdf(report, reportType);
      }
    } catch (exportError) {
      setError(exportError.message || 'The report could not be exported.');
    } finally {
      setExporting(false);
    }
  };

  const selectedTimetable = options.timetables.find((item) => item.id === filters.timetable_id);

  return (
    <section className="reports-dashboard">
      <header className="reports-header">
        <div>
          <span className="welcome-kicker">Live timetable analytics</span>
          <h2>Reports</h2>
          <p>Workload calculations and constraint checks are generated from the selected saved timetable.</p>
        </div>
        <div className="report-header-actions">
          <button type="button" className="btn-secondary" disabled={!report || exporting} onClick={() => exportReport('excel')}>
            <FiDownload /> {exporting ? 'Preparing…' : 'Export Excel'}
          </button>
          <button type="button" className="btn-secondary" disabled={!report || exporting} onClick={() => exportReport('pdf')}>
            <FiFileText /> Export PDF
          </button>
          <button type="button" className="icon-button" disabled={loading || optionsLoading} onClick={() => {
            if (filters.timetable_id) setFilters((current) => ({ ...current }));
          }} title="Refresh report">
            <FiRefreshCw />
          </button>
        </div>
      </header>

      <div className="report-filter-panel">
        <label>
          Report
          <select value={reportType} onChange={(event) => setReportType(event.target.value)}>
            <option value="workload">Faculty workload</option>
            <option value="accuracy">Timetable accuracy &amp; validation</option>
          </select>
        </label>
        <label>
          Department
          <select value={filters.department_id} onChange={(event) => updateFilter('department_id', event.target.value)}>
            <option value="">All departments</option>
            {options.departments.map((item) => <option key={item.id} value={item.id}>{item.name} ({item.code})</option>)}
          </select>
        </label>
        <label>
          Semester
          <select value={filters.semester_id} onChange={(event) => updateFilter('semester_id', event.target.value)}>
            <option value="">All semesters</option>
            {options.semesters.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        <label>
          Academic year
          <select value={filters.academic_year} onChange={(event) => updateFilter('academic_year', event.target.value)}>
            <option value="">All years</option>
            {academicYears.map((year) => <option key={year} value={year}>{year}</option>)}
          </select>
        </label>
        <label className="report-timetable-filter">
          Generated timetable
          <select value={filters.timetable_id} onChange={(event) => updateFilter('timetable_id', event.target.value)}>
            <option value="">Select a timetable</option>
            {availableTimetables.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name} · {item.semester_name || 'Semester'} · {item.generated_at ? new Date(item.generated_at).toLocaleDateString() : 'Date unavailable'}
              </option>
            ))}
          </select>
        </label>
      </div>

      {selectedTimetable ? (
        <p className="report-generated-at">
          {selectedTimetable.semester_name || 'Semester unavailable'} · Academic year {selectedTimetable.academic_year || 'unavailable'}
          {' · '}Generated {report?.generated_at ? new Date(report.generated_at).toLocaleString() : 'pending'}
        </p>
      ) : null}

      <div className="report-switcher" role="tablist" aria-label="Report type">
        <button type="button" role="tab" aria-selected={reportType === 'workload'} className={reportType === 'workload' ? 'active' : ''} onClick={() => setReportType('workload')}>
          Faculty workload
        </button>
        <button type="button" role="tab" aria-selected={reportType === 'accuracy'} className={reportType === 'accuracy' ? 'active' : ''} onClick={() => setReportType('accuracy')}>
          Timetable validation
        </button>
      </div>

      {error ? <div className="report-error" role="alert">{error}</div> : null}
      {optionsLoading || loading ? <div className="report-loading" aria-live="polite">Generating report from timetable data…</div> : null}
      {!optionsLoading && !loading && !filters.timetable_id ? (
        <div className="report-empty-state">
          <FiFileText />
          <h3>No generated timetable selected</h3>
          <p>Generate or select a timetable to calculate reports from its saved sessions.</p>
        </div>
      ) : null}
      {!loading && reportType === 'workload' && report ? (
        <WorkloadReport
          report={report}
          selectedFacultyId={selectedFacultyId}
          onSelectFaculty={setSelectedFacultyId}
        />
      ) : null}
      {!loading && reportType === 'accuracy' && report ? <AccuracyReport report={report} /> : null}
      {report ? <p className="report-formula-note"><strong>Report source:</strong> {report.timetable?.name || 'Selected generated timetable'}; the selected filter values are applied to every displayed chart, table, and export.</p> : null}
    </section>
  );
}
