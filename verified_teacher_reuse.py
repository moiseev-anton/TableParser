"""Reuse verified initial corrections only while the surname has one catalog identity."""
import copy
import json
from datetime import datetime, timezone
import re

from review_queue import CONTEXT_FIELDS, item_id, proposed
from teacher_names import full_name_key
from verified_warning_reuse import values

POLICY = 'verified_teacher_initials_v2'


def surface_key(text):
    key=full_name_key(text)
    if key: return key
    text=(text or '').strip().casefold()
    return (text,) if re.fullmatch(r'[а-яёa-z]+(?:-[а-яёa-z]+)*',text) else None


def original_teacher(raw, lesson):
    """Recover only an unambiguous literal teacher surface; no historical alias guessing."""
    subject=lesson.get('subject') or ''
    if not subject or not raw.startswith(subject): return None
    rest=raw[len(subject):].strip()
    for note in lesson.get('annotations',[]):
        text=note.get('raw') or ''
        if not text or rest.count(text)!=1: return None
        rest=rest.replace(text,' ').strip()
    room=lesson.get('classroom')
    if room:
        # A corrected/nonliteral historical room cannot be used to locate a name.
        pattern=r'\s+\(?\s*'+re.escape(room)+r'\s*\)?\s*$'
        rest,n=re.subn(pattern,'',rest)
        if n!=1: return None
    return surface_key(rest.strip())


def choose(records, raw, context, rows, reasons, catalog):
    if set(reasons)!={'unknown_teacher'} or len(rows)!=1:
        return None
    source=rows[0].get('teacher') or ''
    source_key=full_name_key(source)
    surname=source_key[0] if source_key else source.casefold().strip()
    if not re.fullmatch(r'[а-яёa-z]+(?:-[а-яёa-z]+)*',surname):
        return None
    # A valid explicit full name must never be replaced with a different person.
    if any(source_key and source_key==full_name_key(name) for name in catalog.values()):
        return None
    if original_teacher(raw,rows[0])!=surface_key(source): return None
    history=[]
    for r in records:
        if not all(str(r['context'].get(k,''))==str(context[k]) for k in ('sheet_name','group')):
            continue
        if len(r['output'])!=1:
            if r['raw_cell']==raw: return None
            continue
        old=r['output'][0]
        if old.get('subject')!=rows[0].get('subject'): continue
        if r['raw_cell']==raw or original_teacher(r['raw_cell'],old)==surface_key(source):
            history.append(r)
    if not history:
        return None
    targets={r['output'][0].get('teacher') for r in history}
    if len(targets)!=1: return None
    target=next(iter(targets)); key=full_name_key(target)
    if not key or key[0]!=surname: return None
    names=[name for name in catalog.values() if
           (full_name_key(name) or ((name or '').strip().split(' ')[0].casefold(),))[0]==surname]
    if len(names)!=1 or names[0]!=target: return None
    expected=values(dict(rows[0],teacher=target))
    expected.pop('classroom')
    if any({k:v for k,v in values(r['output'][0]).items() if k!='classroom'}!=expected for r in history): return None
    return dict(teacher=target,ids=[r['id'] for r in history])


def reuse(lessons, items, ctx):
    service=ctx.teacher_service
    if service is None: return lessons,items
    catalog={r.id:r.short_name for r in service.repo.items}
    now=datetime.now(timezone.utc)
    with ctx.store.connect() as db:
        records=[dict(r) for r in db.execute('SELECT id,raw_cell,context,output,confirmed_at '
            'FROM confirmed_corrections WHERE id NOT IN (SELECT correction_id FROM correction_revocations)')]
    records=[dict(r,context=json.loads(r['context']),output=json.loads(r['output'])) for r in records
             if datetime.fromisoformat(r['confirmed_at'])<=now]
    output=copy.deepcopy(lessons); indexed={}; remaining=[]
    for row in output:
        indexed.setdefault(item_id(row['raw_cell'],{k:str(row[k]) for k in CONTEXT_FIELDS}),[]).append(row)
    for item in items:
        rows=indexed.get(item['id'],[])
        reasons=set(item['reasons'])
        eligible='unknown_teacher' in reasons and reasons <= {'unknown_teacher','unresolved_parenthesis'}
        selected=choose(records,item['raw_cell'],item['context'],rows,['unknown_teacher'],catalog) if eligible else None
        if not selected or rows[0].get('review_status')!='needs_review':
            remaining.append(item); continue
        row=rows[0]
        residual=sorted(reasons-{'unknown_teacher'})
        row.update(teacher_original=row['teacher'],teacher=selected['teacher'],
            review_status='needs_review' if residual else 'parsed',parse_source='verified_teacher_reuse',
            automatic_review_rule=POLICY,prior_confirmation_ids=json.dumps(selected['ids']))
        if residual:
            updated=copy.deepcopy(item)
            updated['reasons']=residual
            updated['decision']['lessons']=proposed(rows)
            updated['automatic_steps']=[dict(rule=POLICY,correction_ids=selected['ids'],
                                            resolved_reason='unknown_teacher')]
            remaining.append(updated)
    return output,remaining
