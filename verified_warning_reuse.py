"""Reuse exact verified parentheses or teacher absence without changing lesson values."""
import copy
import json
import re
from datetime import datetime, timezone

from review_queue import CONTEXT_FIELDS, item_id

POLICY = 'verified_subject_parentheses_v1'
ABSENT_TEACHER_POLICY = 'verified_absent_teacher_v1'
PARENTHESES_LAYOUT_POLICY = 'verified_subject_parentheses_layout_v1'


def text_tokens(text):
    """Ignore whitespace only; retain letters, numbers, case and every punctuation mark."""
    return tuple(re.findall(r'\w+|[^\w\s]', text or ''))


def literal_without_room(raw, row):
    room = row.get('classroom')
    if not room:
        return text_tokens(raw)
    # Only an exact, balanced, terminal room is removable. No fuzzy room recovery.
    stripped, count = re.subn(r'\s*\(\s*' + re.escape(room) + r'\s*\)\s*$', '', raw)
    return text_tokens(stripped) if count == 1 else None


def layout_parentheses_support(records, raw, context, rows, reasons):
    if set(reasons) != {'unresolved_parenthesis'} or len(rows) != 1:
        return []
    row = rows[0]
    # Reuse the existing check of balanced, literal subject parentheses.
    probe = dict(id=0, raw_cell=raw, context=context, output=[row])
    if not support([probe], raw, context, rows, reasons):
        return []
    key = literal_without_room(raw, row)
    if key is None:
        return []
    scoped = [r for r in records if all(str(r['context'].get(k,'')) == str(context[k])
               for k in ('sheet_name','group'))]
    matching_raw = {r['raw_cell'] for r in scoped if (text_tokens(r['raw_cell']) == text_tokens(raw)
               or any(literal_without_room(r['raw_cell'],old) == key for old in r['output']))}
    history = [r for r in scoped if r['raw_cell'] in matching_raw]
    def comparable(lesson):
        result = values(lesson)
        result.pop('classroom')
        result['subject'] = text_tokens(result['subject'])
        return result
    if not history or any(len(r['output']) != 1 or comparable(r['output'][0]) != comparable(row) for r in history):
        return []
    return [r['id'] for r in history]


def absent_teacher_support(records, raw, context, rows, reasons):
    if set(reasons) != {'missing_teacher'} or len(rows) != 1:
        return []
    row = rows[0]
    if row.get('teacher') or not row.get('subject') or row.get('diagnostics'):
        return []
    history = [r for r in records if r['raw_cell'] == raw and all(
        str(r['context'].get(k, '')) == str(context[k]) for k in ('sheet_name', 'group'))]
    if not history or any(len(r['output']) != 1 or values(r['output'][0]) != values(row) for r in history):
        return []
    return [r['id'] for r in history]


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
        policy, suppressed = POLICY, 'unresolved_parenthesis'
        if not ids:
            ids=layout_parentheses_support(records,item['raw_cell'],item['context'],rows,item['reasons'])
            policy=PARENTHESES_LAYOUT_POLICY
        if not ids:
            ids=absent_teacher_support(records,item['raw_cell'],item['context'],rows,item['reasons'])
            policy, suppressed = ABSENT_TEACHER_POLICY, 'missing_teacher'
        if not ids or any(r.get('review_status')!='needs_review' for r in rows):
            remaining.append(item)
            continue
        previous=rows[0].get('automatic_review_rule')
        all_ids=sorted(set(ids+json.loads(rows[0].get('prior_confirmation_ids') or '[]')))
        rows[0].update(diagnostics=[d for d in rows[0].get('diagnostics',[]) if d!=suppressed],
            review_status='parsed',parse_source='verified_rules_reuse' if previous else 'verified_warning_reuse',
            prior_confirmation_ids=json.dumps(all_ids),automatic_review_rule=(previous+';'+policy) if previous else policy,
            suppressed_diagnostics=json.dumps([suppressed]))
    return output,remaining
