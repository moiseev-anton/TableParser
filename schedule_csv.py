"""CSV contract: append structured annotations without shifting legacy columns."""
import csv
import json
from pathlib import Path

FIELDNAMES = ['date', 'lesson_number', 'part', 'subject', 'teacher', 'group',
              'subgroup', 'classroom', 'raw_cell', 'sheet_name', 'notes',
              'teacher_known', 'classroom_known', 'annotations', 'diagnostics',
              'parse_source', 'correction_ids', 'review_status']


def write_schedule(stream, lessons):
    writer = csv.DictWriter(stream, fieldnames=FIELDNAMES)
    writer.writeheader()
    for lesson in lessons:
        row = dict(lesson)
        for field in ('annotations', 'diagnostics', 'correction_ids'):
            row[field] = json.dumps(row.get(field, []), ensure_ascii=False)
        writer.writerow(row)


def write_schedule_file(path, lessons):
    """Disable Windows newline translation: csv already emits CRLF."""
    with Path(path).open('w', encoding='utf-8-sig', newline='') as stream:
        write_schedule(stream, lessons)
