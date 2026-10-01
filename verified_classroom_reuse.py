"""Automatically reuse verified visual-letter room fixes in the same raw/group."""
import copy
import json
from datetime import datetime, timezone

from classroom_proposals import build_index, choose
from review_queue import CONTEXT_FIELDS, item_id, proposed
from verified_warning_reuse import values

POLICY='verified_classroom_visual_v1'
NUMERIC_POLICY='verified_classroom_extra_digit_v1'


def numeric_target(records, raw, context, row, catalog):
    """Two distinct verified occurrences may establish one extra digit, never a new room."""
    original = row.get('classroom') or ''
    if len(original) != 5 or not original.isascii() or not original.isdigit():
        return None
    titles = [r.title for r in catalog]
    if original in titles:
        return None  # A now-valid explicit room always wins over earlier corrections.
    history = [r for r in records if r['raw_cell'] == raw and all(
        str(r['context'].get(k, '')) == str(context[k]) for k in ('sheet_name', 'group'))]
    occurrences = {(r['context'].get('date'), str(r['context'].get('lesson_number')))
                   for r in history if r['context'].get('date') and r['context'].get('lesson_number') is not None}
    if len(occurrences) < 2:
        return None
    targets = {r['output'][0].get('classroom') for r in history if len(r['output']) == 1}
    if len(targets) != 1:
        return None
    target = next(iter(targets))
    if (not target or len(target) != 4 or not target.isascii() or not target.isdigit()
            or titles.count(target) != 1
            or target not in {original[:i] + original[i+1:] for i in range(5)}):
        return None
    return target if support(records, raw, context, row, target) else None


def support(records, raw, context, row, target):
    history=[r for r in records if r['raw_cell']==raw and all(
        str(r['context'].get(k,''))==str(context[k]) for k in ('sheet_name','group'))]
    if not history: return []
    expected=values(dict(row,classroom=target))
    # Do not transfer other entity or structural edits together with a room correction.
    if any(len(r['output'])!=1 or values(r['output'][0])!=expected for r in history): return []
    return [r['id'] for r in history]


def reuse(lessons, items, ctx):
    output=copy.deepcopy(lessons)
    service=getattr(ctx,'classroom_service',None)
    if service is None: return output,items
    index=build_index(service.repo.items)
    with ctx.store.connect() as db:
        records=[dict(r) for r in db.execute('SELECT id,raw_cell,context,output,confirmed_at FROM confirmed_corrections '
            'WHERE id NOT IN (SELECT correction_id FROM correction_revocations)')]
    now=datetime.now(timezone.utc)
    records=[dict(r,context=json.loads(r['context']),output=json.loads(r['output'])) for r in records
             if datetime.fromisoformat(r['confirmed_at'])<=now]
    grouped={}
    for row in output:
        grouped.setdefault(item_id(row['raw_cell'],{k:str(row[k]) for k in CONTEXT_FIELDS}),[]).append(row)
    remaining=[]
    for source_item in items:
        rows=grouped.get(source_item['id'],[])
        if (len(rows)!=1 or rows[0].get('review_status')!='needs_review'
            or source_item.get('status')!='pending' or 'unknown_classroom' not in source_item['reasons']
            or 'conflicting_confirmations' in source_item['reasons']):
            remaining.append(source_item)
            continue
        row=rows[0]
        suggestion=choose(row.get('classroom'),index=index)
        target=suggestion['candidates'][0]['title'] if suggestion['status']=='proposal' else None
        policy=POLICY
        if not target:
            target=numeric_target(records,source_item['raw_cell'],source_item['context'],row,service.repo.items)
            if target:
                policy=NUMERIC_POLICY
                suggestion=dict(candidates=[dict(title=target)])
        ids=support(records,source_item['raw_cell'],source_item['context'],row,target) if target else []
        if not ids:
            remaining.append(source_item)
            continue
        original=row['classroom']
        previous=row.get('automatic_review_rule')
        row.update(classroom=target,parse_source='verified_rules_reuse' if previous else 'verified_classroom_reuse',
            automatic_review_rule=(previous+';'+policy) if previous else policy,
            prior_confirmation_ids=json.dumps(sorted(set(ids+json.loads(row.get('prior_confirmation_ids') or '[]')))),
            classroom_proposal=json.dumps(dict(original=original,candidates=suggestion['candidates'],
                policy=policy,confirmation_ids=ids,status='verified_reuse'),ensure_ascii=False))
        item=copy.deepcopy(source_item)
        item['reasons']=[r for r in item['reasons'] if r!='unknown_classroom']
        row['review_status']='needs_review' if item['reasons'] else 'parsed'
        if item['reasons']:
            item['decision']['lessons']=proposed(rows)
            item.setdefault('automatic_steps',[]).append(dict(policy=policy,confirmation_ids=ids))
            remaining.append(item)
    return output,remaining
