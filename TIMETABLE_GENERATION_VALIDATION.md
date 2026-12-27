# Timetable generation validation

Source dataset: `C:\Users\gsinc\Downloads\Ontology_Timetable_Dataset_corrected_v2.xlsx`

Each schedule was generated from the relational workbook in an isolated in-memory database. No timetable from the reference workbook was imported as generated output.

| Semester | Result | Sessions | Hard conflicts | Fitness |
|---:|---|---:|---:|---:|
| 3 | valid | 96 | 0 | 88.13 |
| 5 | valid | 75 | 0 | 89.35 |
| 7 | valid | 50 | 0 | 86.85 |

## Semester 3: valid

| Section | Subject | Theory required | Theory generated | Lab required per batch | Lab per batch | Status |
|---|---|---:|---:|---:|---|---|
| A | BCS303 | 4 | 4 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| A | BCS302 | 4 | 4 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| A | BCS301 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| A | BCS304 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| A | BCSL305 | 0 | 0 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| A | BCS306A | 4 | 4 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| B | BCS303 | 4 | 4 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| B | BCS302 | 4 | 4 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| B | BCS301 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| B | BCS304 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| B | BCSL305 | 0 | 0 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| B | BCS306A | 4 | 4 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| C | BCS303 | 4 | 4 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| C | BCS302 | 4 | 4 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| C | BCS301 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| C | BCS304 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| C | BCSL305 | 0 | 0 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| C | BCS306A | 4 | 4 | 2 | B1: 2, B2: 2, B3: 2 | PASS |

### Conflict validation

- **consecutive_subject_days**: Subject BCS302 in A has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS302 in B has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS306A in B has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS302 in C has unnecessary consecutive-day repetition


## Semester 5: valid

| Section | Subject | Theory required | Theory generated | Lab required per batch | Lab per batch | Status |
|---|---|---:|---:|---:|---|---|
| A | BESK508 | 2 | 2 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| A | BCSL504 | 0 | 0 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| A | BRMK557 | 2 | 2 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| A | BRM557 | 2 | 2 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| A | BCS586 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| A | BCS501 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| A | BCS503 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| A | BCS502 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| B | BESK508 | 2 | 2 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| B | BCSL504 | 0 | 0 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| B | BRMK557 | 2 | 2 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| B | BRM557 | 2 | 2 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| B | BCS586 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| B | BCS501 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| B | BCS503 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| B | BCS502 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| C | BESK508 | 2 | 2 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| C | BCSL504 | 0 | 0 | 2 | B1: 2, B2: 2, B3: 2 | PASS |
| C | BRMK557 | 2 | 2 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| C | BRM557 | 2 | 2 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| C | BCS586 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| C | BCS501 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| C | BCS503 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |
| C | BCS502 | 4 | 4 | 0 | B1: 0, B2: 0, B3: 0 | PASS |

### Conflict validation

- **consecutive_subject_days**: Subject BCS502 in A has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS503 in A has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS502 in B has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BRM557 in B has unnecessary consecutive-day repetition


## Semester 7: valid

| Section | Subject | Theory required | Theory generated | Lab required per batch | Lab per batch | Status |
|---|---|---:|---:|---:|---|---|
| A | BCS786 | 12 | 12 | 0 | B1: 0, B2: 0 | PASS |
| A | BCSL707 | 0 | 0 | 2 | B1: 2, B2: 2 | PASS |
| A | BCS702 | 3 | 3 | 0 | B1: 0, B2: 0 | PASS |
| A | BCS703 | 3 | 3 | 0 | B1: 0, B2: 0 | PASS |
| A | BCSL706 | 0 | 0 | 2 | B1: 2, B2: 2 | PASS |
| A | BCS701 | 3 | 3 | 0 | B1: 0, B2: 0 | PASS |
| B | BCS786 | 12 | 12 | 0 | B1: 0, B2: 0 | PASS |
| B | BCSL707 | 0 | 0 | 2 | B1: 2, B2: 2 | PASS |
| B | BCS702 | 3 | 3 | 0 | B1: 0, B2: 0 | PASS |
| B | BCS703 | 3 | 3 | 0 | B1: 0, B2: 0 | PASS |
| B | BCSL706 | 0 | 0 | 2 | B1: 2, B2: 2 | PASS |
| B | BCS701 | 3 | 3 | 0 | B1: 0, B2: 0 | PASS |

### Conflict validation

- **consecutive_subject_days**: Subject BCS701 in A has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS702 in A has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS786 in A has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS701 in B has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS702 in B has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS703 in B has unnecessary consecutive-day repetition
- **consecutive_subject_days**: Subject BCS786 in B has unnecessary consecutive-day repetition
