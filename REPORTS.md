# Workload and timetable quality reports

The Reports area calculates results from the selected saved timetable and the
institution's current academic records. It does not use sample faculty, sample
schedules, or a predictive-model accuracy percentage. Reports are read-only and
do not change timetable generation or database schema.

## Filters and APIs

All report endpoints require an authenticated administrator. The institution ID
comes from the JWT and is applied to timetable, semester, department, room,
faculty, and time-slot queries.

- `GET /api/reports/options` returns institution-scoped departments, semesters,
  and generated timetables.
- `GET /api/reports/faculty-workload` returns workload rows for all faculty in
  the selected timetable.
- `GET /api/reports/faculty-workload/<faculty_id>` returns one faculty member's
  detailed workload.
- `GET /api/reports/timetable-accuracy` returns summary, check totals, and
  violation details.
- `GET /api/reports/timetable-accuracy/violations` returns the violation list
  and validation summary.

The endpoints accept `department_id`, `semester_id`, `academic_year`, and
`timetable_id`. The selected timetable is authoritative for actual sessions.
When no timetable ID is supplied, the newest matching active timetable is
preferred. The frontend exports the same filtered response shown in the report
to Excel or PDF.

There is no academic-year column. The year label is derived from the semester's
start and end calendar years. A missing matching timetable is returned as a
not-found error rather than a successful empty report.

## Faculty workload formulas

- Expected hours/week are the sum of each linked subject's `hours_per_week`
  across sections in the selected semester that contain that subject.
- Expected lab blocks/week are derived as `ceil(hours_per_week / 2)` for
  lab-required subjects because the current schema has no separate lab-hour
  field. Other expected session counts use the subject's weekly hours.
- Actual assignments are distinct `ClassSession` IDs from the selected
  timetable. Primary and secondary faculty assignments are each counted for
  the faculty member concerned.
- One lab `ClassSession` counts as one lab session. Teaching periods are the
  sum of `duration_slots`; teaching hours use the configured time-slot
  duration for each occupied slot. A two-slot lab therefore remains one
  session while contributing two teaching periods/hours when those slots are
  each one hour.
- Underloaded means actual hours are below expected hours. Overloaded means
  actual hours exceed the stored weekly faculty limit. Optimal means expected
  hours are met without exceeding that limit. If no expected allocation can be
  derived, status is shown as unavailable rather than assuming a workload.
- Remaining/unassigned workload is `max(expected hours - actual hours, 0)`.
  The signed remaining-expected value is also available in the detailed row.

The model has no designation or attendance/completion fields. Those values are
shown as unavailable; scheduled sessions are not represented as attended or
completed classes.

## Timetable validation and score

The validator evaluates persisted sessions against the current database,
ontology rules, and scheduling configuration. Applicable hard checks include
session coverage, faculty and room conflicts, section conflicts (while allowing
explicitly distinct simultaneous lab batches), faculty assignment/subject
allocation, faculty availability, configured daily/weekly limits, room
availability, room capacity/type, active time slots, configured working days
and breaks, weekly subject hours, lab duration/contiguity/batch/room, and
consistent primary faculty allocation for theory sessions.

Soft checks are included only where the current ontology and stored faculty
preferences define them: morning/evening preference and balanced workload. The
workload comfort threshold for the latter follows `OntologyEngine` (80% of the
configured weekly limit). No score is assigned to unconfigured preferences.

For each hard category:

`Hard compliance (%) = passed applicable hard checks / total applicable hard checks * 100`

For configured soft categories:

`Soft satisfaction (%) = satisfied configured soft checks / total applicable configured soft checks * 100`

The application settings `REPORT_HARD_WEIGHT` and `REPORT_SOFT_WEIGHT` default
to `0.8` and `0.2`. When hard and soft checks both exist, the overall score is
the weighted average using those settings. If no soft checks apply, the score
is hard compliance alone and the report explains that choice. If no hard checks
apply, hard compliance and the overall score are N/A.

Validation status is `INCOMPLETE` when scheduled records or required curriculum
hours/lab sessions are missing; otherwise it is `INVALID` if any hard check
fails, and `VALID` only when applicable hard checks exist and all pass. An
incomplete timetable can still show hard failures in the check table; it is
never marked valid based on a high score.

## Current source limits

The current schema/ontology does not store designation, attendance, an
institution-specific opening-hours range, daily subject caps, separate theory
and lab hour totals, faculty custom preferred time slots, lab batch-size
allocations, or configured rules for timetable gaps and consecutive classes.
Those are reported as unavailable/not evaluated rather than guessed. Changing
these limits requires adding and maintaining the relevant configuration in
the project first.
