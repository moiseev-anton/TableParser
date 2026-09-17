"""Build conservative historical features from explicit, dated confirmations."""
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone

from teacher_ml import canonical_subject, identity

LOCAL = timezone(timedelta(hours=3))


def read_records(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows=[dict(r) for r in db.execute('SELECT c.*, r.revoked_at FROM confirmed_corrections c '
            'LEFT JOIN correction_revocations r ON r.correction_id=c.id ORDER BY c.id')]
    for row in rows:
        for key in ('context','output'): row[key]=json.loads(row[key])
    return rows


def merge(events, records, catalog, swaps, *, seen, query_context):
    """No same-occurrence evidence, no future lessons, no unresolved conflicting votes."""
    cutoff=datetime.fromisoformat(seen)
    if cutoff.tzinfo is None: cutoff=cutoff.replace(tzinfo=LOCAL)
    groups=defaultdict(list)
    for row in records:
        context=row['context']
        if not all(context.get(k) for k in ('sheet_name','group','date','lesson_number')):
            continue  # Broad rules are not individual historical lessons.
        confirmed=datetime.fromisoformat(row['confirmed_at'])
        if confirmed>=cutoff: continue
        groups[identity(context)].append(row)
    blocked=set(groups) | {identity(query_context)}
    result=[dict(e) for e in events if identity(e) not in blocked]
    details=[]
    for key,rows in groups.items():
        if key==identity(query_context): continue
        active=[r for r in rows if not r['revoked_at'] or datetime.fromisoformat(r['revoked_at'])>=cutoff]
        variants=set()
        for row in active:
            # Multi-part/subgroup confirmations need their own history counting policy.
            if len(row['output'])!=1:
                variants.add(None)
                continue
            lesson=row['output'][0]
            ids=[i for i,name in catalog.items() if name==lesson.get('teacher')]
            if len(ids)!=1 or not lesson.get('subject'):
                variants.add(None)
            else:
                variants.add((ids[0],canonical_subject(lesson['subject'],swaps)))
        if len(variants)!=1 or None in variants:
            details.append(dict(context=list(key),status='excluded_conflict_or_unknown'))
            continue
        teacher,subject=next(iter(variants))
        ready=max(max(datetime.fromisoformat(r['confirmed_at']).astimezone(LOCAL) for r in active),
            datetime.fromisoformat(active[0]['context']['date']).replace(tzinfo=LOCAL)+timedelta(days=1))
        if ready>=cutoff: continue
        ids=[r['id'] for r in active]
        result.append(dict(active[0]['context'],teacher_id=teacher,subject=subject,
            ready=ready.isoformat()[:16],kind='confirmed_live',source='confirmations:'+','.join(map(str,ids))))
        details.append(dict(context=list(key),status='added',confirmation_ids=ids))
    return result,details
