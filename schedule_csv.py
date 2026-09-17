"""CSV contract: structured annotations plus a derived string for synchronization."""
import csv
import json
from pathlib import Path
from review_queue import CONTEXT_FIELDS, item_id

FIELDNAMES = ['date', 'lesson_number', 'part', 'subject', 'annotation', 'teacher', 'group',
              'subgroup', 'classroom', 'raw_cell', 'sheet_name', 'notes',
              'teacher_known', 'classroom_known', 'annotations', 'diagnostics',
              'parse_source', 'correction_ids', 'review_status', 'review_action', 'review_comment', 'review_cell_id',
              'teacher_original', 'suggested_teacher', 'teacher_proposal_reason', 'teacher_proposal_applied',
              'teacher_proposal_policy', 'teacher_model_sha256',
              'teacher_history_policy', 'teacher_history_sha256', 'teacher_history_confirmation_ids',
              'prior_confirmation_ids', 'review_scope',
              'automatic_review_rule', 'suppressed_diagnostics', 'extraction_original',
              'extraction_model_sha256','extraction_proposal_policy','extraction_proposal_reason']


def annotation_text(annotations):
    """Use canonical display names, never raw spellings or duration markers."""
    return ', '.join(title for note in (annotations or [])
                     if (title := (note.get('text') or '').strip()))


def write_schedule(stream, lessons):
    writer = csv.DictWriter(stream, fieldnames=FIELDNAMES)
    writer.writeheader()
    for lesson in lessons:
        row = dict(lesson)
        if 'raw_cell' in row and all(k in row for k in CONTEXT_FIELDS):
            row['review_cell_id'] = item_id(row['raw_cell'], {k: str(row[k]) for k in CONTEXT_FIELDS})
        row['annotation'] = annotation_text(row.get('annotations'))
        for field in ('annotations', 'diagnostics', 'correction_ids'):
            row[field] = json.dumps(row.get(field, []), ensure_ascii=False)
        writer.writerow(row)


def write_schedule_file(path, lessons):
    """Disable Windows newline translation: csv already emits CRLF."""
    with Path(path).open('w', encoding='utf-8-sig', newline='') as stream:
        write_schedule(stream, lessons)
    # Preserve the exact exported baseline before the owner edits the CSV.
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        baseline = list(csv.DictReader(stream))
    Path(str(path) + '.review.json').write_text(
        json.dumps(dict(schema_version=1, rows=baseline), ensure_ascii=False, indent=2), encoding='utf-8')
