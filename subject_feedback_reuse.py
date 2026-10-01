"""Scoped review suggestions from active CSV feedback; never global aliases."""
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone

from subject_feedback import extract
from teacher_ml import identity


def load(path, *, as_of=None):
    index=defaultdict(list)
    now=as_of or datetime.now(timezone.utc)
    if now.tzinfo is None: raise ValueError('as_of must include timezone')
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        revoked={r['correction_id'] for r in db.execute('SELECT correction_id,revoked_at FROM correction_revocations')
                 if datetime.fromisoformat(r['revoked_at'])<=now}
        for record in db.execute('SELECT * FROM confirmed_corrections'):
            if record['id'] in revoked: continue
            if datetime.fromisoformat(record['confirmed_at'])>now: continue
            context=json.loads(record['context'])
            if not context.get('group') or not context.get('sheet_name'): continue
            for feedback in extract(record['evidence'],json.loads(record['output'])):
                if feedback.get('original'):
                    index[(context['sheet_name'],context['group'],feedback['original'])].append(
                        dict(feedback,context=context,confirmation_id=record['id']))
    return dict(index)


def suggest(index, subject, context):
    records=[r for r in index.get((context['sheet_name'],context['group'],subject),[])
             if identity(r['context'])!=identity(context)]
    if not records: return None
    ids=sorted({r['confirmation_id'] for r in records})
    base=dict(original=subject,automatic_application=False,feedback_confirmation_ids=ids)
    if any(r['status']=='unresolved_structure' for r in records):
        return dict(base,status='feedback_conflict',candidates=[])
    finals={r.get('final') for r in records}
    if len(finals)!=1 or not next(iter(finals)):
        return dict(base,status='feedback_conflict',candidates=[])
    target=next(iter(finals))
    if target==subject: return dict(base,status='feedback_kept_original',candidates=[])
    return dict(base,status='review_suggestion',candidates=[dict(subject=target,
        basis='scoped_csv_feedback',authority='same_group_owner_review',confirmation_ids=ids)])
