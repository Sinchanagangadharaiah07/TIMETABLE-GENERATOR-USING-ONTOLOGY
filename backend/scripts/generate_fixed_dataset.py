"""Generate the canonical RVITM dataset workbooks from the uploaded RVITM timetable.

Outputs:
- Ontology_Timetable_Dataset.csv (multi-sheet workbook read by ml/training.py and uploader)
- Ontology_Timetable_Dataset_fixed.xlsx (identical relational workbook with explicit section mappings)
"""

from pathlib import Path
from openpyxl import Workbook


ROOT_DIR = Path(__file__).resolve().parents[2]


def build_workbook() -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)

    def add_sheet(title, headers, rows):
        ws = wb.create_sheet(title=title)
        ws.append(headers)
        for row in rows:
            ws.append(row)
        return ws

    # 1. programs
    add_sheet(
        'programs',
        ['Program_ID', 'Department', 'Program_Name', 'Duration', 'Scheme'],
        [
            ['PRG001', 'CSE', 'Computer Science and Engineering', '4 Years', 'VTU 2022 Scheme'],
        ],
    )

    # 2. sections (with home rooms aligned to RVITM timetable)
    add_sheet(
        'sections',
        ['Section_ID', 'Department', 'Semester', 'Section', 'Strength', 'Advisor'],
        [
            ['SEC001', 'CSE', 3, 'A', 60, 'Dr. Nagabhushana P'],
            ['SEC002', 'CSE', 3, 'B', 60, 'Dr. Gangadharaiah YH'],
            ['SEC003', 'CSE', 3, 'C', 60, 'Dr. Sushma MP'],
            ['SEC004', 'CSE', 5, 'A', 60, 'Dr. Savitha G'],
            ['SEC005', 'CSE', 5, 'B', 60, 'Prof. Rachana M S'],
            ['SEC006', 'CSE', 5, 'C', 60, 'Dr. Malini Patil'],
            ['SEC007', 'CSE', 7, 'A', 55, 'Prof. Prabhavathi K'],
            ['SEC008', 'CSE', 7, 'B', 55, 'Dr. Surbhi Agrawal'],
        ],
    )

    # 3. batches
    batches_rows = []
    idx = 1
    for sem, secs, batch_list in [
        (3, ['A', 'B', 'C'], ['B1', 'B2', 'B3']),
        (5, ['A', 'B', 'C'], ['B1', 'B2', 'B3']),
        (7, ['A', 'B'], ['B1', 'B2']),
    ]:
        for sec in secs:
            for b in batch_list:
                batches_rows.append([f'BAT{idx:03d}', 'CSE', sem, sec, b])
                idx += 1
    add_sheet('batches', ['Batch_ID', 'Department', 'Semester', 'Section', 'Batch'], batches_rows)

    # 4. classrooms
    classrooms_rows = [
        ['CR001', 'L3-13', 'Classroom L3-13', 'Classroom', 'Academic Block - L Wing', 3, 60, 'General', 'Yes', 'Yes', 'No', 'TRUE'],
        ['CR002', 'L3-14', 'Classroom L3-14', 'Classroom', 'Academic Block - L Wing', 3, 60, 'General', 'Yes', 'Yes', 'No', 'TRUE'],
        ['CR003', 'L3-15', 'Classroom L3-15', 'Classroom', 'Academic Block - L Wing', 3, 60, 'General', 'Yes', 'Yes', 'No', 'TRUE'],
        ['CR004', 'L4-14', 'Classroom L4-14', 'Classroom', 'Academic Block - L Wing', 4, 60, 'General', 'Yes', 'Yes', 'No', 'TRUE'],
        ['CR005', 'L4-15', 'Classroom L4-15', 'Classroom', 'Academic Block - L Wing', 4, 60, 'General', 'Yes', 'Yes', 'No', 'TRUE'],
        ['CR006', 'L5-15', 'Classroom L5-15', 'Classroom', 'Academic Block - L Wing', 5, 60, 'General', 'Yes', 'Yes', 'No', 'TRUE'],
        ['CR007', 'L3-18', 'Classroom L3-18', 'Classroom', 'Academic Block - L Wing', 3, 60, 'General', 'Yes', 'Yes', 'No', 'TRUE'],
        ['CR008', 'L1-10', 'Lab L1-10', 'Lab', 'Academic Block - L Wing', 1, 30, 'CSE', 'Yes', 'No', 'No', 'TRUE'],
        ['CR009', 'L2-13', 'Lab L2-13', 'Lab', 'Academic Block - L Wing', 2, 30, 'CSE', 'Yes', 'No', 'No', 'TRUE'],
        ['CR010', 'L4-11', 'Lab L4-11', 'Lab', 'Academic Block - L Wing', 4, 30, 'CSE', 'Yes', 'No', 'No', 'TRUE'],
        ['CR011', 'L5-11', 'Lab L5-11', 'Lab', 'Academic Block - L Wing', 5, 30, 'CSE', 'Yes', 'No', 'No', 'TRUE'],
        ['CR012', 'L115', 'Classroom L115', 'Classroom', 'Academic Block - L Wing', 1, 60, 'General', 'Yes', 'Yes', 'No', 'TRUE'],
        ['CR013', 'MCA Seminar Hall', 'MCA Seminar Hall', 'Seminar Hall', 'Academic Block - L Wing', 1, 150, 'General', 'Yes', 'Yes', 'Yes', 'TRUE'],
    ]
    add_sheet(
        'classrooms',
        ['Room_ID', 'Room_Number', 'Room_Name', 'Room_Type', 'Building', 'Floor', 'Capacity', 'Department', 'Has_Projector', 'Has_SmartBoard', 'Has_AC', 'Available'],
        classrooms_rows,
    )

    # 5. faculty (F001..F036 from RVITM timetable + CSV)
    faculty_rows = [
        ['F001', 'Dr. Nagabhushana P', 'NP', 'Associate Professor', 'CSE', 'nagabhushana.p@rvitm.edu.in', '+91-9998042257', 'Mathematics', 'Full-Time', 18, 'Active'],
        ['F002', 'Dr. Syeda Aiyesha U', 'SAU', 'Associate Professor', 'CSE', 'syeda.aiyesha@rvitm.edu.in', '+91-9120888271', 'Object Oriented Programming', 'Full-Time', 18, 'Active'],
        ['F003', 'Dr. Roopashree S', 'RS', 'Associate Professor', 'CSE', 'roopashree.s@rvitm.edu.in', '+91-9597154770', 'Object Oriented Programming', 'Full-Time', 18, 'Active'],
        ['F004', 'Dr. Malini Patil', 'MP', 'Associate Professor', 'CSE', 'malini.patil@rvitm.edu.in', '+91-9441198046', 'Digital Design & AI', 'Full-Time', 18, 'Active'],
        ['F005', 'Prof. Padmasree N', 'PN', 'Assistant Professor', 'CSE', 'padmasree.n@rvitm.edu.in', '+91-9390063315', 'Digital Design', 'Full-Time', 18, 'Active'],
        ['F006', 'Prof. Rashmi U', 'UR', 'Assistant Professor', 'CSE', 'rashmi.u@rvitm.edu.in', '+91-9608403265', 'Digital Design', 'Full-Time', 18, 'Active'],
        ['F007', 'Prof. Srividhya R', 'SVR', 'Assistant Professor', 'CSE', 'srividhya.r@rvitm.edu.in', '+91-9233883535', 'Operating Systems', 'Full-Time', 18, 'Active'],
        ['F008', 'Dr. Anitha J', 'AJ', 'Associate Professor', 'CSE', 'anitha.j@rvitm.edu.in', '+91-9175492594', 'Operating Systems & AI', 'Full-Time', 18, 'Active'],
        ['F009', 'Dr. Anil Kumar B', 'AK', 'Associate Professor', 'CSE', 'anil.kumar@rvitm.edu.in', '+91-9260516663', 'Computer Networks & Cloud', 'Full-Time', 18, 'Active'],
        ['F010', 'Prof. Rachana M S', 'RMS', 'Assistant Professor', 'CSE', 'rachana.m@rvitm.edu.in', '+91-9964482496', 'Theory of Computation', 'Full-Time', 18, 'Active'],
        ['F011', 'Prof. Prabhavathi K', 'PK', 'Assistant Professor', 'CSE', 'prabhavathi.k@rvitm.edu.in', '+91-9582582788', 'Data Visualization & TOC', 'Full-Time', 18, 'Active'],
        ['F012', 'Dr. Deepak N A', 'DNA', 'Associate Professor', 'CSE', 'deepak.n@rvitm.edu.in', '+91-9102900472', 'Computer Networks & CNS', 'Full-Time', 18, 'Active'],
        ['F013', 'Dr. Mallanagouda Patil', 'MGP', 'Associate Professor', 'CSE', 'mallanagouda.patil@rvitm.edu.in', '+91-9288782632', 'Data Structures', 'Full-Time', 18, 'Active'],
        ['F014', 'Dr. Surbhi Agrawal', 'SA', 'Associate Professor', 'CSE', 'surbhi.agrawal@rvitm.edu.in', '+91-9062836067', 'Data Structures & BDA', 'Full-Time', 18, 'Active'],
        ['F015', 'Prof. Sudheendra B S', 'SBS', 'Assistant Professor', 'CSE', 'sudheendra.b@rvitm.edu.in', '+91-9545792285', 'Operating Systems & NoSQL', 'Full-Time', 18, 'Active'],
        ['F016', 'New Faculty', 'NF', 'Assistant Professor', 'CSE', 'new.faculty@rvitm.edu.in', '+91-9224621439', 'General CSE Labs', 'Full-Time', 20, 'Active'],
        ['F017', 'Dr. Savitha G', 'SG', 'Associate Professor', 'CSE', 'savitha.g@rvitm.edu.in', '+91-9414758833', 'Software Engineering', 'Full-Time', 18, 'Active'],
        ['F018', 'Dr. Nandita B', 'NB', 'Associate Professor', 'CSE', 'nandita.b@rvitm.edu.in', '+91-9233160947', 'Web Technologies & OOP', 'Full-Time', 18, 'Active'],
        ['F019', 'Dr. Shashidhar V', 'SV', 'Associate Professor', 'CSE', 'shashidhar.v@rvitm.edu.in', '+91-9098566371', 'IoT & Cryptography', 'Full-Time', 18, 'Active'],
        ['F020', 'Dr. Durga Prasad', 'DP', 'Associate Professor', 'CSE', 'durga.prasad@rvitm.edu.in', '+91-9182055966', 'Research Methodology', 'Full-Time', 18, 'Active'],
        ['F021', 'Mrs. Shridevi A Desai', 'SAD', 'Assistant Professor', 'CSE', 'shridevi.a@rvitm.edu.in', '+91-9172331554', 'Data Structures', 'Full-Time', 18, 'Active'],
        ['F022', 'Mrs. Pavithra M N', 'PMN', 'Assistant Professor', 'CSE', 'pavithra.m@rvitm.edu.in', '+91-9449792712', 'Digital Design / Web Technology', 'Full-Time', 18, 'Active'],
        ['F023', 'Dr. Shrishail M', 'SM', 'Associate Professor', 'CSE', 'shrishail.m@rvitm.edu.in', '+91-9051802398', 'Operating Systems / SEPM', 'Full-Time', 18, 'Active'],
        ['F024', 'Prof. Manjusha K', 'MK', 'Assistant Professor', 'CSE', 'manjusha.k@rvitm.edu.in', '+91-9198610837', 'Computer Networks', 'Full-Time', 18, 'Active'],
        ['F025', 'Mrs. Bhavya N Javagal', 'BJ', 'Assistant Professor', 'CSE', 'bhavya.n@rvitm.edu.in', '+91-9906234157', 'Theory of Computation', 'Full-Time', 18, 'Active'],
        ['F026', 'Dr. Gajanan M Naik', 'GMN', 'Associate Professor', 'CSE', 'gajanan.m@rvitm.edu.in', '+91-9067501254', 'Environmental Studies & IPR', 'Full-Time', 18, 'Active'],
        ['F027', 'Dr. Lokesh P', 'LP', 'Associate Professor', 'CSE', 'lokesh.p@rvitm.edu.in', '+91-9132490227', 'Research Methodology & IPR', 'Full-Time', 18, 'Active'],
        ['F028', 'Dr. Manish Kumar', 'MKR', 'Associate Professor', 'CSE', 'manish.kumar@rvitm.edu.in', '+91-9529071220', 'Research Methodology & IPR', 'Full-Time', 18, 'Active'],
        ['F029', 'Prof. Tejas C M', 'TCM', 'Assistant Professor', 'CSE', 'tejas.c@rvitm.edu.in', '+91-9474000294', 'Environmental Studies', 'Full-Time', 18, 'Active'],
        ['F030', 'Mr. Raghu', 'MR', 'Instructor', 'CSE', 'raghu@rvitm.edu.in', '+91-9614322273', 'Physical Education / Yoga', 'Part-Time', 18, 'Active'],
        ['F031', 'Dr. Hema M S', 'HMS', 'Associate Professor', 'CSE', 'hema.m@rvitm.edu.in', '+91-9501249521', 'Big Data Analytics', 'Full-Time', 18, 'Active'],
        ['F032', 'Dr. Koushik S', 'KS', 'Associate Professor', 'CSE', 'koushik.s@rvitm.edu.in', '+91-9080243434', 'Parallel Computing', 'Full-Time', 18, 'Active'],
        ['F033', 'Dr. Shantala K', 'SK', 'Associate Professor', 'CSE', 'shantala.k@rvitm.edu.in', '+91-9284078080', 'Environmental Studies & OE', 'Full-Time', 18, 'Active'],
        ['F034', 'Dr. Gangadharaiah YH', 'GYH', 'Associate Professor', 'CSE', 'gangadharaiah.yh@rvitm.edu.in', '+91-9845011221', 'Mathematics for CSE', 'Full-Time', 18, 'Active'],
        ['F035', 'Dr. Sushma MP', 'SMP', 'Associate Professor', 'CSE', 'sushma.mp@rvitm.edu.in', '+91-9845011222', 'Mathematics for CSE', 'Full-Time', 18, 'Active'],
        ['F036', 'Dr. C Solaimuthu', 'CSM', 'Associate Professor', 'CSE', 'c.solaimuthu@rvitm.edu.in', '+91-9845011223', 'Image Processing & Open Elective', 'Full-Time', 18, 'Active'],
    ]
    add_sheet(
        'faculty',
        ['Faculty_ID', 'Faculty_Name', 'Initials', 'Designation', 'Department', 'Email', 'Phone', 'Specialization', 'Employment_Type', 'Max_Hours_Per_Week', 'Status'],
        faculty_rows,
    )

    # 6. faculty_availability
    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
    avail_rows = []
    for f in faculty_rows:
        for d in days:
            avail_rows.append([f[0], d, '09:00', '17:00', 'Available'])
    add_sheet('faculty_availability', ['Faculty_ID', 'Day', 'Start_Time', 'End_Time', 'Status'], avail_rows)

    # 7. room_availability
    room_avail_rows = []
    for r in classrooms_rows:
        for d in days:
            room_avail_rows.append([r[0], d, '09:00', '17:00', 'Available'])
    add_sheet('room_availability', ['Room_ID', 'Day', 'Start_Time', 'End_Time', 'Status'], room_avail_rows)

    # 8. subjects (clean numeric Lab_Hours & Theory_Hours aligned with RVITM scheme)
    subjects_rows = [
        ['BCS301', 'Mathematics for CSE', 'Semester 3', 'CSE', 4, 4, 0, 0, 4, 'Theory', 'Core'],
        ['BCS302', 'Digital Design & Computer Organization', 'Semester 3', 'CSE', 4, 4, 2, 0, 6, 'Theory', 'Core'],
        ['BCS303', 'Operating Systems', 'Semester 3', 'CSE', 4, 4, 2, 0, 6, 'Theory', 'Core'],
        ['BCS304', 'Data Structures & Applications', 'Semester 3', 'CSE', 4, 4, 0, 0, 4, 'Theory', 'Core'],
        ['BCSL305', 'Data Structures Laboratory', 'Semester 3', 'CSE', 1, 0, 2, 0, 2, 'Lab', 'Core'],
        ['BCS306A', 'Object Oriented Programming with Java', 'Semester 3', 'CSE', 4, 4, 2, 0, 6, 'Theory', 'Core'],
        ['BCS358D', 'Data Visualization with Python', 'Semester 3', 'CSE', 1, 0, 2, 0, 2, 'Lab', 'Elective'],
        ['BCK307', 'Social Connect & Responsibility', 'Semester 3', 'CSE', 1, 1, 0, 0, 1, 'Theory', 'Audit'],
        ['BNSK359', 'National Service Scheme', 'Semester 3', 'CSE', 0, 0, 0, 0, 0, 'Activity', 'Audit'],
        ['BPEK359', 'Physical Education', 'Semester 3', 'CSE', 0, 0, 0, 0, 0, 'Activity', 'Audit'],
        ['BYOK359', 'Yoga', 'Semester 3', 'CSE', 0, 0, 0, 0, 0, 'Activity', 'Audit'],
        ['BCS501', 'Software Engineering & Project Management', 'Semester 5', 'CSE', 4, 4, 0, 0, 4, 'Theory', 'Core'],
        ['BCS502', 'Computer Networks', 'Semester 5', 'CSE', 4, 4, 2, 0, 6, 'Theory', 'Core'],
        ['BCS503', 'Theory of Computation', 'Semester 5', 'CSE', 4, 4, 0, 0, 4, 'Theory', 'Core'],
        ['BCSL504', 'Web Technology Laboratory', 'Semester 5', 'CSE', 1, 0, 2, 0, 2, 'Lab', 'Core'],
        ['BCS515B', 'Artificial Intelligence', 'Semester 5', 'CSE', 3, 3, 0, 0, 3, 'Theory', 'Elective'],
        ['BCS515C', 'Professional Elective II', 'Semester 5', 'CSE', 3, 3, 0, 0, 3, 'Theory', 'Elective'],
        ['BRMK557', 'Research Methodology & IPR', 'Semester 5', 'CSE', 3, 3, 0, 0, 3, 'Theory', 'Core'],
        ['BESK508', 'Environmental Studies', 'Semester 5', 'CSE', 1, 1, 0, 0, 1, 'Theory', 'Audit'],
        ['BCS586', 'Mini Project', 'Semester 5', 'CSE', 2, 0, 2, 0, 2, 'Lab', 'Core'],
        ['BCS701', 'Internet of Things', 'Semester 7', 'CSE', 3, 3, 0, 0, 3, 'Theory', 'Core'],
        ['BCS702', 'Parallel Computing', 'Semester 7', 'CSE', 3, 3, 0, 0, 3, 'Theory', 'Core'],
        ['BCS703', 'Cryptography & Network Security', 'Semester 7', 'CSE', 3, 3, 0, 0, 3, 'Theory', 'Core'],
        ['BCS714D', 'Big Data Analytics', 'Semester 7', 'CSE', 3, 3, 0, 0, 3, 'Theory', 'Elective'],
        ['BME755A', 'Open Elective (BDIP/NTM/AI)', 'Semester 7', 'CSE', 3, 3, 0, 0, 3, 'Theory', 'OpenElective'],
        ['BCSL706', 'IoT Laboratory', 'Semester 7', 'CSE', 1, 0, 2, 0, 2, 'Lab', 'Core'],
        ['BCSL707', 'Parallel Computing Laboratory', 'Semester 7', 'CSE', 1, 0, 2, 0, 2, 'Lab', 'Core'],
    ]
    add_sheet(
        'subjects',
        ['Subject_Code', 'Subject_Name', 'Semester', 'Department', 'Credits', 'Theory_Hours', 'Lab_Hours', 'Tutorial_Hours', 'Hours_Per_Week', 'Type', 'Category'],
        subjects_rows,
    )

    # 9. semester_subjects
    sem_subj_rows = [
        [3, 'BCS301', 'Yes'],
        [3, 'BCS302', 'Yes'],
        [3, 'BCS303', 'Yes'],
        [3, 'BCS304', 'Yes'],
        [3, 'BCSL305', 'Yes'],
        [3, 'BCS306A', 'Yes'],
        [3, 'BCS358D', 'No'],
        [3, 'BCK307', 'No'],
        [3, 'BNSK359', 'No'],
        [3, 'BPEK359', 'No'],
        [3, 'BYOK359', 'No'],
        [5, 'BCS501', 'Yes'],
        [5, 'BCS502', 'Yes'],
        [5, 'BCS503', 'Yes'],
        [5, 'BCSL504', 'Yes'],
        [5, 'BCS515B', 'No'],
        [5, 'BCS515C', 'No'],
        [5, 'BRMK557', 'Yes'],
        [5, 'BESK508', 'Yes'],
        [5, 'BCS586', 'Yes'],
        [7, 'BCS701', 'Yes'],
        [7, 'BCS702', 'Yes'],
        [7, 'BCS703', 'Yes'],
        [7, 'BCSL706', 'Yes'],
        [7, 'BCSL707', 'Yes'],
        [7, 'BCS714D', 'No'],
        [7, 'BME755A', 'No'],
    ]
    add_sheet('semester_subjects', ['Semester', 'Subject_Code', 'Mandatory'], sem_subj_rows)

    # 10. faculty_subject (exact RVITM allocations with Role & Section!)
    faculty_subj_rows = [
        # Semester 3 Theory
        ['F001', 'BCS301', 'Theory', 'High', 6, 'A'],
        ['F034', 'BCS301', 'Theory', 'High', 6, 'B'],
        ['F035', 'BCS301', 'Theory', 'High', 6, 'C'],
        ['F004', 'BCS302', 'Theory', 'High', 6, 'A'],
        ['F006', 'BCS302', 'Theory', 'High', 5, 'B'],
        ['F005', 'BCS302', 'Theory', 'High', 5, 'C'],
        ['F007', 'BCS303', 'Theory', 'High', 5, 'A'],
        ['F008', 'BCS303', 'Theory', 'High', 6, 'B'],
        ['F015', 'BCS303', 'Theory', 'High', 5, 'C'],
        ['F013', 'BCS304', 'Theory', 'High', 7, 'A'],
        ['F013', 'BCS304', 'Theory', 'High', 7, 'B'],
        ['F014', 'BCS304', 'Theory', 'High', 6, 'C'],
        ['F002', 'BCS306A', 'Theory', 'High', 6, 'A'],
        ['F018', 'BCS306A', 'Theory', 'High', 6, 'B'],
        ['F003', 'BCS306A', 'Theory', 'High', 6, 'C'],
        ['F021', 'BCK307', 'Theory', 'Medium', 4, 'A'],
        ['F022', 'BCK307', 'Theory', 'Medium', 4, 'B'],
        ['F023', 'BCK307', 'Theory', 'Medium', 4, 'C'],
        ['F030', 'BYOK359', 'Activity', 'High', 5, 'A'],

        # Semester 3 Labs
        ['F004', 'BCS302', 'Lab', 'High', 6, 'A'],
        ['F005', 'BCS302', 'Lab', 'High', 5, 'A'],
        ['F006', 'BCS302', 'Lab', 'High', 5, 'B'],
        ['F005', 'BCS302', 'Lab', 'High', 5, 'B'],
        ['F006', 'BCS302', 'Lab', 'High', 5, 'C'],
        ['F022', 'BCS302', 'Lab', 'High', 4, 'C'],
        ['F016', 'BCS302', 'Lab', 'Medium', 2, ''],

        ['F007', 'BCS303', 'Lab', 'High', 5, 'A'],
        ['F008', 'BCS303', 'Lab', 'High', 6, 'A'],
        ['F009', 'BCS303', 'Lab', 'High', 6, 'A'],
        ['F008', 'BCS303', 'Lab', 'High', 6, 'B'],
        ['F015', 'BCS303', 'Lab', 'High', 5, 'B'],
        ['F009', 'BCS303', 'Lab', 'High', 6, 'B'],
        ['F015', 'BCS303', 'Lab', 'High', 5, 'C'],
        ['F007', 'BCS303', 'Lab', 'High', 5, 'C'],

        ['F013', 'BCSL305', 'Lab', 'High', 7, 'A'],
        ['F015', 'BCSL305', 'Lab', 'High', 5, 'A'],
        ['F014', 'BCSL305', 'Lab', 'High', 6, 'A'],
        ['F003', 'BCSL305', 'Lab', 'High', 6, 'A'],
        ['F013', 'BCSL305', 'Lab', 'High', 7, 'B'],
        ['F014', 'BCSL305', 'Lab', 'High', 6, 'B'],
        ['F014', 'BCSL305', 'Lab', 'High', 6, 'C'],
        ['F018', 'BCSL305', 'Lab', 'High', 5, 'C'],
        ['F010', 'BCSL305', 'Lab', 'High', 5, 'C'],
        ['F016', 'BCSL305', 'Lab', 'Medium', 2, ''],

        ['F002', 'BCS306A', 'Lab', 'High', 6, 'A'],
        ['F003', 'BCS306A', 'Lab', 'High', 6, 'A'],
        ['F018', 'BCS306A', 'Lab', 'High', 6, 'B'],
        ['F012', 'BCS306A', 'Lab', 'High', 5, 'B'],
        ['F003', 'BCS306A', 'Lab', 'High', 6, 'C'],
        ['F002', 'BCS306A', 'Lab', 'High', 6, 'C'],
        ['F016', 'BCS306A', 'Lab', 'Medium', 2, ''],

        ['F010', 'BCS358D', 'Lab', 'High', 5, 'A'],
        ['F011', 'BCS358D', 'Lab', 'High', 5, 'A'],
        ['F012', 'BCS358D', 'Lab', 'High', 5, 'A'],
        ['F012', 'BCS358D', 'Lab', 'High', 5, 'B'],
        ['F010', 'BCS358D', 'Lab', 'High', 5, 'B'],
        ['F003', 'BCS358D', 'Lab', 'High', 5, 'B'],
        ['F011', 'BCS358D', 'Lab', 'High', 5, 'C'],
        ['F010', 'BCS358D', 'Lab', 'High', 5, 'C'],
        ['F016', 'BCS358D', 'Lab', 'Medium', 2, ''],

        # Semester 5 Theory & Labs
        ['F017', 'BCS501', 'Theory', 'High', 6, 'A'],
        ['F010', 'BCS501', 'Theory', 'High', 5, 'B'],
        ['F023', 'BCS501', 'Theory', 'High', 6, 'C'],

        ['F009', 'BCS502', 'Theory', 'High', 6, 'A'],
        ['F012', 'BCS502', 'Theory', 'High', 6, 'B'],
        ['F024', 'BCS502', 'Theory', 'High', 5, 'C'],
        ['F009', 'BCS502', 'Lab', 'High', 6, 'A'],
        ['F012', 'BCS502', 'Lab', 'High', 6, 'A'],
        ['F002', 'BCS502', 'Lab', 'High', 6, 'A'],
        ['F012', 'BCS502', 'Lab', 'High', 6, 'B'],
        ['F009', 'BCS502', 'Lab', 'High', 6, 'B'],
        ['F002', 'BCS502', 'Lab', 'High', 6, 'B'],
        ['F024', 'BCS502', 'Lab', 'High', 5, 'C'],
        ['F012', 'BCS502', 'Lab', 'High', 5, 'C'],
        ['F016', 'BCS502', 'Lab', 'Medium', 2, ''],

        ['F010', 'BCS503', 'Theory', 'High', 5, 'A'],
        ['F011', 'BCS503', 'Theory', 'High', 5, 'B'],
        ['F025', 'BCS503', 'Theory', 'High', 5, 'C'],

        ['F018', 'BCSL504', 'Lab', 'High', 6, 'A'],
        ['F017', 'BCSL504', 'Lab', 'High', 6, 'A'],
        ['F018', 'BCSL504', 'Lab', 'High', 6, 'B'],
        ['F017', 'BCSL504', 'Lab', 'High', 6, 'B'],
        ['F022', 'BCSL504', 'Lab', 'High', 5, 'C'],
        ['F016', 'BCSL504', 'Lab', 'Medium', 2, ''],

        ['F008', 'BCS515B', 'Theory', 'High', 6, 'A'],
        ['F004', 'BCS515B', 'Theory', 'High', 6, 'B'],
        ['F023', 'BCS515B', 'Theory', 'High', 5, 'C'],

        ['F015', 'BCS515C', 'Theory', 'High', 5, 'A'],
        ['F018', 'BCS515C', 'Theory', 'High', 5, 'B'],
        ['F031', 'BCS515C', 'Theory', 'High', 5, 'C'],

        ['F020', 'BRMK557', 'Theory', 'High', 6, 'A'],
        ['F028', 'BRMK557', 'Theory', 'High', 6, 'B'],
        ['F027', 'BRMK557', 'Theory', 'High', 6, 'C'],

        ['F033', 'BESK508', 'Theory', 'High', 6, 'A'],
        ['F026', 'BESK508', 'Theory', 'High', 6, 'B'],
        ['F029', 'BESK508', 'Theory', 'High', 5, 'C'],

        ['F017', 'BCS586', 'Lab', 'High', 5, 'A'],
        ['F020', 'BCS586', 'Lab', 'High', 5, 'A'],
        ['F023', 'BCS586', 'Lab', 'High', 5, 'B'],
        ['F024', 'BCS586', 'Lab', 'High', 5, 'B'],
        ['F025', 'BCS586', 'Lab', 'High', 5, 'C'],
        ['F029', 'BCS586', 'Lab', 'High', 5, 'C'],

        # Semester 7 Theory & Labs
        ['F019', 'BCS701', 'Theory', 'High', 6, 'A'],
        ['F021', 'BCS701', 'Theory', 'High', 5, 'B'],
        ['F009', 'BCS702', 'Theory', 'High', 6, 'A'],
        ['F018', 'BCS702', 'Theory', 'High', 6, 'B'],
        ['F012', 'BCS703', 'Theory', 'High', 6, 'A'],
        ['F019', 'BCS703', 'Theory', 'High', 6, 'B'],
        ['F011', 'BCS714D', 'Theory', 'High', 6, 'A'],
        ['F014', 'BCS714D', 'Theory', 'High', 6, 'B'],
        ['F027', 'BME755A', 'Theory', 'High', 6, 'A'],
        ['F036', 'BME755A', 'Theory', 'High', 6, 'B'],
        ['F033', 'BME755A', 'Theory', 'Medium', 5, ''],

        ['F019', 'BCSL706', 'Lab', 'High', 6, 'A'],
        ['F025', 'BCSL706', 'Lab', 'High', 5, 'A'],
        ['F021', 'BCSL706', 'Lab', 'High', 5, 'B'],
        ['F019', 'BCSL706', 'Lab', 'High', 6, 'B'],
        ['F032', 'BCSL707', 'Lab', 'High', 6, 'A'],
        ['F015', 'BCSL707', 'Lab', 'High', 5, 'A'],
        ['F032', 'BCSL707', 'Lab', 'High', 6, 'B'],
        ['F011', 'BCSL707', 'Lab', 'High', 5, 'B'],
    ]
    add_sheet(
        'faculty_subject',
        ['Faculty_ID', 'Subject_Code', 'Role', 'Preference', 'Experience_Years', 'Section'],
        faculty_subj_rows,
    )

    # 11. timetable_slots
    add_sheet(
        'timetable_slots',
        ['Slot_ID', 'Start_Time', 'End_Time', 'Duration', 'Type'],
        [
            ['SLT01', '09:00', '10:00', 60, 'Theory'],
            ['SLT02', '10:00', '11:00', 60, 'Theory'],
            ['SLT_SB', '11:00', '11:20', 20, 'Short Break'],
            ['SLT03', '11:20', '12:20', 60, 'Theory'],
            ['SLT04', '12:20', '13:20', 60, 'Theory'],
            ['SLT_LB', '13:20', '14:00', 40, 'Lunch Break'],
            ['SLT05', '14:00', '15:00', 60, 'Theory'],
            ['SLT06', '15:00', '16:00', 60, 'Theory'],
            ['SLT07', '16:00', '17:00', 60, 'Theory'],
        ],
    )

    return wb


def main():
    wb = build_workbook()
    csv_path = ROOT_DIR / 'Ontology_Timetable_Dataset.csv'
    xlsx_path = ROOT_DIR / 'Ontology_Timetable_Dataset_fixed.xlsx'
    wb.save(csv_path)
    wb.save(xlsx_path)
    wb.close()
    print(f'Saved canonical dataset to {csv_path} and {xlsx_path}')


if __name__ == '__main__':
    main()
