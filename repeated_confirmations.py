"""Reuse consistent explicit decisions as review proposals, never broaden consent."""

import copy
import json

from knowledge_store import encode
from review_queue import CONTEXT_FIELDS, item_id


def suggest(store, raw, context):
    with store.connect() as db:
        rows = db.execute('SELECT id,context,output FROM confirmed_corrections WHERE raw_cell=? '
            'AND id NOT IN (SELECT correction_id FROM correction_revocations)', (raw,)).fetchall()
    matching = [r for r in rows if all(str(json.loads(r['context']).get(k,'')) == str(context.get(k,''))
                                      for k in ('sheet_name', 'group'))]
    outputs = {r['output'] for r in matching}
    if len(outputs) != 1:
        return None
    lessons = json.loads(next(iter(outputs)))
    if len(lessons) != 1:
        return None  # Structural changes/deletions need their own explicit review.
    return dict(lessons=lessons, correction_ids=[r['id'] for r in matching])


def prefill_repeated_confirmations(lessons, items, ctx):
    output = copy.deepcopy(lessons)
    indexed = {}
    for row in output:
        indexed.setdefault(item_id(row['raw_cell'], {k:str(row[k]) for k in CONTEXT_FIELDS}), []).append(row)
    for item in items:
        rows = indexed.get(item['id'], [])
        if len(rows) != 1 or rows[0].get('review_status') != 'needs_review' or item['conflicting_correction_ids']:
            continue
        proposal = suggest(ctx.store, item['raw_cell'], item['context'])
        if not proposal:
            continue
        lesson = proposal['lessons'][0]
        # A removed or ambiguous catalog entity must not return via old reviews.
        if any(lesson.get(field) and (service is None or not service.repo.is_exists(lesson[field]))
               for field,service in [('teacher',ctx.teacher_service), ('classroom',ctx.classroom_service)]):
            continue
        rows[0].update(lesson)
        rows[0].update(review_status='needs_review', parse_source='prior_confirmation_proposal',
                       prior_confirmation_ids=encode(proposal['correction_ids']))
        item['decision']['lessons'] = copy.deepcopy(proposal['lessons'])
        item['prior_confirmation_proposal'] = dict(proposal, automatic_confirmation=False)
    return output
