import React, { useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Area,
  AreaChart,
  Legend,
  Line,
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
import { FiArrowLeft, FiDownload, FiEye, FiFileText, FiRefreshCw } from 'react-icons/fi';

import { apiFetch } from '../lib/api';
import {
  exportFacultyWorkloadExcel,
  exportReportPdf,
  exportSingleFacultyPdf,
  exportTimetableAccuracyExcel,
} from '../lib/exportReports';

const CHART_COLORS = ['#2563eb', '#7c3aed', '#0f766e', '#f59e0b', '#dc2626', '#0891b2'];
const STATUS_COLORS = {
  Underloaded: '#f59e0b',
  'Normal Load': '#16a34a',
  Optimal: '#16a34a',
  Overloaded: '#dc2626',
  'Cannot determine': '#64748b',
  'Cannot Determine': '#64748b',
  Unavailable: '#94a3b8',
};

const formatNumber = (value, digits = 1) => (
  value == null || Number.isNaN(Number(value)) ? '-' : Number(value).toFixed(digits)
);
const formatWorkloadHours = (value) => {
  if (value == null || Number.isNaN(Number(value))) return 'Not configured';
  const number = Number(value);
  return `${Number.isInteger(number) ? number : number.toFixed(1)} Hours`;
};

const getActualWorkloadHours = (row) => {
  const componentFields = ['theory_hours', 'lab_hours', 'project_hours'];
  if (componentFields.some((key) => row[key] != null)) {
    return Number(componentFields.reduce((total, key) => total + (Number(row[key]) || 0), 0).toFixed(2));
  }
  return Number(row.actual_hours_per_week) || 0;
};

const getMaximumWorkloadHours = (row) => {
  const value = Number(row.maximum_hours_per_week);
  return Number.isFinite(value) && value > 0 ? value : null;
};

const getWorkloadStatus = (row) => {
  const maximum = getMaximumWorkloadHours(row);
  if (maximum == null) return 'Cannot Determine';
  const actual = getActualWorkloadHours(row);
  if (actual > maximum) return 'Overloaded';
  if (actual < maximum) return 'Underloaded';
  return 'Normal Load';
};

const getRemainingWorkloadHours = (row) => {
  const maximum = getMaximumWorkloadHours(row);
  return maximum == null ? null : Number(Math.max(0, maximum - getActualWorkloadHours(row)).toFixed(2));
};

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

const FacultyWorkloadTooltip = ({ active, payload, label }) => {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  return (
    <div className="report-workload-tooltip">
      <strong>{label}</strong>
      <span>Assigned hours: {formatNumber(row.Actual)} h/week</span>
      <span>Status: {row.status}</span>
      {row.Minimum != null ? <span>Minimum threshold: {formatNumber(row.Minimum)} h</span> : null}
      {row.Maximum != null ? <span>Maximum limit: {formatNumber(row.Maximum)} h</span> : null}
    </div>
  );
};

function WorkloadReport({ report, selectedFacultyId, onSelectFaculty, onDownloadFaculty }) {
  const rows = report?.faculty || [];
  const [search, setSearch] = useState('');
  const selectedFaculty = rows.find((row) => row.faculty_id === selectedFacultyId);
  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter((row) => (
      (row.faculty_name || '').toLowerCase().includes(q)
      || (row.employee_id || '').toLowerCase().includes(q)
      || (row.department || '').toLowerCase().includes(q)
      || (row.assigned_subjects || []).some((s) => `${s.code} ${s.name}`.toLowerCase().includes(q))
    ));
  }, [rows, search]);

  const theoryLab = rows.filter((row) => row.theory_hours || row.lab_hours || row.project_hours).map((row) => ({
    name: row.faculty_name,
    Theory: row.theory_hours,
    Lab: row.lab_hours,
    Project: row.project_hours || 0,
  }));
  const totalWorkload = rows.map((row) => ({
    name: row.faculty_name,
    Actual: getActualWorkloadHours(row),
    Minimum: row.minimum_hours_per_week == null ? null : Number(row.minimum_hours_per_week),
    Maximum: getMaximumWorkloadHours(row),
    status: getWorkloadStatus(row),
  }));
  const workloadStatusLegend = [
    { label: 'Underloaded', matches: ['Underloaded'] },
    { label: 'Normal Load', matches: ['Normal Load', 'Optimal'] },
    { label: 'Overloaded', matches: ['Overloaded'] },
    { label: 'Cannot Determine', matches: ['Cannot Determine'] },
  ].map((category) => ({
    ...category,
    color: STATUS_COLORS[category.label],
    count: totalWorkload.filter((item) => category.matches.includes(item.status)).length,
  }));
  const statusData = Object.entries(report?.workload_status_distribution || {}).map(([name, value]) => ({
    name,
    value,
  }));

  if (selectedFaculty) {
    const workloadStatusLabel = getWorkloadStatus(selectedFaculty);
    const actualHours = getActualWorkloadHours(selectedFaculty);
    const maximumHours = getMaximumWorkloadHours(selectedFaculty);
    const workloadStatusClass = workloadStatusLabel === 'Underloaded'
      ? 'underloaded'
      : workloadStatusLabel === 'Normal Load'
        ? 'normal-load'
        : workloadStatusLabel === 'Overloaded'
          ? 'overloaded'
          : 'cannot-determine';
    const clashCount = (selectedFaculty.violations || []).filter((violation) => (
      /conflict|clash/i.test(violation.constraint || '')
    )).length;

    return (
      <section className="report-panel faculty-detail-panel">
        <div className="faculty-report-toolbar">
          <h3>Faculty Workload Report</h3>
          <button type="button" className="btn-secondary" onClick={() => onSelectFaculty('')}>
            <FiArrowLeft /> Back to All Faculty
          </button>
          <button type="button" className="btn-secondary" onClick={() => onDownloadFaculty(selectedFaculty)}>
            <FiDownload /> Download PDF
          </button>
        </div>

        <div className="faculty-report-identity">
          <div className="faculty-report-avatar" aria-hidden="true">
            {(selectedFaculty.faculty_name || 'Faculty').split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase()}
          </div>
          <div>
            <h3>{selectedFaculty.faculty_name}</h3>
            <p>
              <span>ID <strong>{selectedFaculty.employee_id || '-'}</strong></span>
              <span>{selectedFaculty.designation || 'Faculty'}</span>
              <span>{selectedFaculty.department || '-'}</span>
            </p>
          </div>
          <div className="faculty-report-statuses">
            <span className={`report-status ${workloadStatusClass}`}>{workloadStatusLabel}</span>
            <span className="report-status availability-status">{selectedFaculty.availability_status || 'Availability not provided'}</span>
          </div>
        </div>

        <div className="report-summary-grid faculty-report-summary-grid">
          <ReportCard label="Expected weekly hours" value={formatWorkloadHours(maximumHours)} tone="purple" />
          <ReportCard label="Actual assigned hours" value={formatWorkloadHours(actualHours)} />
          <ReportCard label="Theory hours" value={formatWorkloadHours(selectedFaculty.theory_hours)} tone="blue" />
          <ReportCard label="Lab hours" value={formatWorkloadHours(selectedFaculty.lab_hours)} tone="amber" />
          <ReportCard label="Project hours" value={formatWorkloadHours(selectedFaculty.project_hours)} tone="green" />
          <ReportCard label="Remaining workload hours" value={formatWorkloadHours(getRemainingWorkloadHours(selectedFaculty))} tone="red" />
        </div>

        <div className="faculty-assignment-grid">
          <section className="faculty-assignment-card">
            <h4>Assigned subjects <span>{(selectedFaculty.assigned_subjects || []).length}</span></h4>
            <div className="faculty-assignment-chips">
              {(selectedFaculty.assigned_subjects || []).map((subject) => (
                <span key={subject.id}>{subject.code ? `${subject.code} · ` : ''}{subject.name}</span>
              ))}
              {!selectedFaculty.assigned_subjects?.length ? <small>None recorded</small> : null}
            </div>
          </section>
          <section className="faculty-assignment-card">
            <h4>Assigned sections <span>{(selectedFaculty.assigned_sections || []).length}</span></h4>
            <div className="faculty-assignment-chips">
              {(selectedFaculty.assigned_sections || []).map((section) => <span key={section.id}>{section.name}</span>)}
              {!selectedFaculty.assigned_sections?.length ? <small>None recorded</small> : null}
            </div>
          </section>
        </div>

        <div className={`faculty-clash-summary${clashCount ? ' has-clashes' : ''}`}>
          <span className="faculty-clash-icon" aria-hidden="true">!</span>
          <span className="faculty-clash-label">Total Timetable Clashes</span>
          <strong>{clashCount}</strong>
          <span className="faculty-clash-result">{clashCount ? 'Clashes need attention' : 'No Clashes Detected'}</span>
        </div>
      </section>
    );
  }

  return (
    <>
      <div className="report-summary-grid workload-status-summary">
        {workloadStatusLegend.map((category) => (
          <ReportCard
            key={category.label}
            label={category.label}
            value={category.count}
            tone={category.label === 'Underloaded' ? 'amber' : category.label === 'Normal Load' ? 'green' : category.label === 'Overloaded' ? 'red' : 'purple'}
          />
        ))}
      </div>
      <div className="report-chart-grid">
        <ChartPanel title="Theory vs laboratory hours" subtitle="Teaching frequency (hours/week) by faculty">
          {theoryLab.length ? (
            <div className="report-chart-scroll">
              <ResponsiveContainer width="100%" height={Math.max(270, theoryLab.length * 28)}>
                <BarChart data={theoryLab} layout="vertical" margin={{ top: 8, right: 18, bottom: 8, left: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis type="number" />
                  <YAxis type="category" dataKey="name" width={130} />
                  <Tooltip />
                  <Legend />
                  <Bar dataKey="Theory" stackId="hours" fill="#2563eb" />
                  <Bar dataKey="Lab" stackId="hours" fill="#f59e0b" />
                  <Bar dataKey="Project" stackId="hours" fill="#0f766e" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : <EmptyChart />}
        </ChartPanel>
        <ChartPanel title="Faculty Total Weekly Workload" subtitle="Assigned hours against minimum and maximum workload thresholds">
          {totalWorkload.length ? (
            <>
              <div className="report-workload-area-scroll">
                <div style={{ width: `${Math.max(640, totalWorkload.length * 58)}px`, height: 340 }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={totalWorkload} margin={{ top: 10, right: 18, bottom: 8, left: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis dataKey="name" interval={0} angle={-45} textAnchor="end" height={92} tick={{ fontSize: 10 }} />
                      <YAxis type="number" unit=" h" width={62} label={{ value: 'Total assigned teaching hours / week', angle: -90, position: 'insideLeft', style: { fill: '#64748b', fontSize: 10 } }} />
                      <Tooltip content={<FacultyWorkloadTooltip />} />
                      <Legend />
                      <Area
                        dataKey="Actual"
                        name="Assigned hours"
                        type="monotone"
                        stroke="#2563eb"
                        strokeWidth={2.5}
                        fill="#93c5fd"
                        fillOpacity={0.32}
                        activeDot={{ r: 6, stroke: '#ffffff', strokeWidth: 2 }}
                        dot={(props) => (
                          <circle
                            key={`workload-dot-${props.index}`}
                            cx={props.cx}
                            cy={props.cy}
                            r={3.5}
                            fill={STATUS_COLORS[totalWorkload[props.index]?.status || props.payload?.status] || '#64748b'}
                            stroke="#ffffff"
                            strokeWidth={1.5}
                          />
                        )}
                      />
                      <Line dataKey="Minimum" name="Minimum threshold" type="linear" stroke="#7c3aed" strokeWidth={1.5} strokeDasharray="5 4" dot={false} activeDot={false} connectNulls={false} />
                      <Line dataKey="Maximum" name="Maximum limit" type="linear" stroke="#0f766e" strokeWidth={1.5} strokeDasharray="5 4" dot={false} activeDot={false} connectNulls={false} />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              </div>
              <div className="report-workload-legend" aria-label="Workload status colours">
                {workloadStatusLegend.map((category) => (
                  <span key={category.label}><i style={{ background: category.color }} />{category.label} <b>({category.count})</b></span>
                ))}
              </div>
            </>
          ) : <EmptyChart message="No faculty workload data is available." />}
        </ChartPanel>
      </div>

      <section className="report-panel">
        <div className="report-panel-heading" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
          <div>
            <h3>Faculty Workload Cards ({filteredRows.length})</h3>
            <p>View individual faculty workload reports or download personal PDFs.</p>
          </div>
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search faculty by name, ID, or subject..."
            style={{ padding: '8px 12px', borderRadius: 8, border: '1px solid #cbd5e1', minWidth: 260 }}
          />
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))', gap: 16, marginTop: 14 }}>
          {filteredRows.map((row) => (
            <article
              key={row.faculty_id}
              style={{
                border: '1px solid #e2e8f0',
                borderRadius: 12,
                padding: 16,
                background: '#ffffff',
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
                gap: 12,
                boxShadow: '0 2px 8px rgba(15, 23, 42, 0.04)',
              }}
            >
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                  <div>
                    <h4 style={{ margin: 0, fontSize: '1.05rem', color: '#0f172a' }}>{row.faculty_name}</h4>
                    <div style={{ fontSize: '0.82rem', color: '#64748b', marginTop: 2 }}>
                      ID: <strong>{row.employee_id || '-'}</strong> · {row.designation || 'Faculty'}
                    </div>
                    <div style={{ fontSize: '0.82rem', color: '#475569' }}>{row.department || '-'}</div>
                  </div>
                  <span className={`report-status ${getWorkloadStatus(row).toLowerCase().replaceAll(' ', '-')}`}>{getWorkloadStatus(row)}</span>
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8, marginTop: 12, padding: '8px 10px', background: '#f8fafc', borderRadius: 8, fontSize: '0.82rem' }}>
                  <div><span style={{ color: '#64748b', display: 'block' }}>Weekly Hrs</span><strong>{formatNumber(getActualWorkloadHours(row))}h</strong></div>
                  <div><span style={{ color: '#64748b', display: 'block' }}>Theory</span><strong>{row.theory_sessions}</strong></div>
                  <div><span style={{ color: '#64748b', display: 'block' }}>Labs</span><strong>{row.lab_sessions}</strong></div>
                </div>

                <div style={{ marginTop: 10, fontSize: '0.82rem' }}>
                  <strong style={{ color: '#334155', display: 'block', marginBottom: 4 }}>Assigned Subjects:</strong>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                    {(row.assigned_subjects || []).length ? row.assigned_subjects.map((subj) => (
                      <span
                        key={subj.id}
                        style={{
                          background: '#eff6ff',
                          color: '#1d4ed8',
                          padding: '2px 8px',
                          borderRadius: 999,
                          fontSize: '0.75rem',
                          fontWeight: 600,
                        }}
                      >
                        {subj.code}
                      </span>
                    )) : <span style={{ color: '#94a3b8' }}>None assigned</span>}
                  </div>
                </div>
              </div>

              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', paddingTop: 8, borderTop: '1px solid #f1f5f9' }}>
                <button type="button" className="btn-primary btn-small" onClick={() => onSelectFaculty(row.faculty_id)}>
                  <FiEye /> View Report
                </button>
                <button type="button" className="btn-secondary btn-small" onClick={() => onDownloadFaculty(row)}>
                  <FiDownload /> Download Report
                </button>
              </div>
            </article>
          ))}
          {!filteredRows.length ? (
            <p style={{ color: '#64748b' }}>No faculty records match the current filter.</p>
          ) : null}
        </div>
      </section>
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
        <ChartPanel title="Subject frequency report" subtitle="Scheduled theory and lab sessions by subject">
          {(report?.subject_frequencies || []).length ? (
            <ResponsiveContainer width="100%" height={290}>
              <BarChart data={(report.subject_frequencies || []).slice(0, 12)} margin={{ bottom: 40 }}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="subject_code" angle={-25} textAnchor="end" height={60} />
                <YAxis allowDecimals={false} />
                <Tooltip />
                <Legend />
                <Bar dataKey="theory_sessions" name="Theory sessions" stackId="freq" fill="#2563eb" />
                <Bar dataKey="lab_sessions" name="Lab sessions" stackId="freq" fill="#f59e0b" />
              </BarChart>
            </ResponsiveContainer>
          ) : <EmptyChart message="No subject frequency data available." />}
        </ChartPanel>
        <ChartPanel title="Constraint pass/fail frequency" subtitle="Validation checks per constraint">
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
        setFilters({
          department_id: '',
          semester_id: '',
          academic_year: '',
          timetable_id: '',
        });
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
    if (optionsLoading || !options.timetables.length) {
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
  }, [filters, options.timetables.length, optionsLoading, reportType]);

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
      if (!next.semester_id && !next.department_id && !next.academic_year) {
        next.timetable_id = '';
      } else {
        const nextCandidates = options.timetables.filter((item) => matchesSelection(item, next));
        const selected = nextCandidates.find((item) => item.id === next.timetable_id)
          || (next.semester_id ? preferredTimetable(nextCandidates) : null);
        next.timetable_id = selected?.id || '';
      }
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
            <option value="">All active timetables (All semesters)</option>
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
      {!optionsLoading && !loading && !options.timetables.length ? (
        <div className="report-empty-state">
          <FiFileText />
          <h3>No generated timetable available</h3>
          <p>Generate a timetable to calculate reports from its saved sessions.</p>
        </div>
      ) : null}
      {!loading && reportType === 'workload' && report ? (
        <WorkloadReport
          report={report}
          selectedFacultyId={selectedFacultyId}
          onSelectFaculty={setSelectedFacultyId}
          onDownloadFaculty={(row) => exportSingleFacultyPdf(row, report)}
        />
      ) : null}
      {!loading && reportType === 'accuracy' && report ? <AccuracyReport report={report} /> : null}
      {report ? <p className="report-formula-note"><strong>Report source:</strong> {report.timetable?.name || 'Selected generated timetable'}; the selected filter values are applied to every displayed chart, table, and export.</p> : null}
    </section>
  );
}
