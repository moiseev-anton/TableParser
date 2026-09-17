"""Suppress only a previously verified subject-parenthesis warning, not entity errors."""
import copy
import json
from datetime import datetime, timezone

from review_queue import CONTEXT_FIELDS, item_id

POLICY = 'verified_subject_parentheses_v1'


def values(row):
    return {k:row.get(k, [] if k=='annotations' else 0 if k in ('part','subgroup') else None)
            for k in ('subject','teacher','classroom','part','subgroup','annotations')}


def support(records, raw, context, rows, reasons):
    if set(reasons) != {'unresolved_parenthesis'} or len(rows)!=1:
        return []
    subject=rows[0].get('subject') or ''
    if '(' not in subject or subject not in raw:
        return []
    depth=0
    for char in subject:
        depth+=(char=='(')-(char==')')
        if depth<0: return []
    if depth: return []
    history=[r for r in records if r['raw_cell']==raw and all(
        str(r['context'].get(k,''))==str(context[k]) for k in ('sheet_name','group'))]
    if not history or any(len(r['output'])!=1 or values(r['output'][0])!=values(rows[0]) for r in history):
        return []
    return [r['id'] for r in history]


def reuse(lessons, items, ctx):
    now=datetime.now(timezone.utc)
    with ctx.store.connect() as db:
        records=[dict(r) for r in db.execute('SELECT id,raw_cell,context,output,confirmed_at '
            'FROM confirmed_corrections WHERE id NOT IN (SELECT correction_id FROM correction_revocations)')]
    records=[dict(r,context=json.loads(r['context']),output=json.loads(r['output'])) for r in records
             if datetime.fromisoformat(r['confirmed_at'])<=now]
    output=copy.deepcopy(lessons)
    indexed={}
    for row in output:
        indexed.setdefault(item_id(row['raw_cell'],{k:str(row[k]) for k in CONTEXT_FIELDS}),[]).append(row)
    remaining=[]
    for item in items:
        rows=indexed.get(item['id'],[])
        ids=support(records,item['raw_cell'],item['context'],rows,item['reasons'])
        if not ids or any(r.get('review_status')!='needs_review' for r in rows):
            remaining.append(item)
            continue
        previous=rows[0].get('automatic_review_rule')
        all_ids=sorted(set(ids+json.loads(rows[0].get('prior_confirmation_ids') or '[]')))
        rows[0].update(diagnostics=[d for d in rows[0].get('diagnostics',[]) if d!='unresolved_parenthesis'],
            review_status='parsed',parse_source='verified_rules_reuse' if previous else 'verified_warning_reuse',
            prior_confirmation_ids=json.dumps(all_ids),automatic_review_rule=(previous+';'+POLICY) if previous else POLICY,
            suppressed_diagnostics=json.dumps(['unresolved_parenthesis']))
    return output,remaining
