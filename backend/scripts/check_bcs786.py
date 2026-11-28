from openpyxl import load_workbook
import sys, os
# Ensure parent folder (project root) is on sys.path so imports work when running from backend/
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from app import create_app

wb_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'Ontology_Timetable_Dataset_fixed.xlsx'))
print('Checking workbook:', wb_path)
if not os.path.exists(wb_path):
    print('Workbook not found:', wb_path)
    sys.exit(2)
wb = load_workbook(wb_path, data_only=True)
found_sheets=[]
for s in wb.sheetnames:
    ws=wb[s]
    for row in ws.iter_rows(values_only=True):
        if row and any(cell and 'BCS786' in str(cell) for cell in row):
            print('Found BCS786 in sheet',s,'row:',row)
            found_sheets.append(s)

print('Sheets containing BCS786:', found_sheets)

# Check DB
app=create_app()
with app.app_context():
    from models.db_models import Subject
    subj=Subject.query.filter(Subject.code=='BCS786').first()
    print('DB has BCS786 subject:', bool(subj))
    if subj:
        print('  hours_per_week=', subj.hours_per_week, 'requires_lab=', getattr(subj,'requires_lab',None))
        # List sections that include this subject (section_subject association)
        sections = subj.sections if hasattr(subj, 'sections') else []
        print('  Linked to sections:', [sec.name for sec in sections])
