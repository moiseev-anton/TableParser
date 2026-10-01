"""Attach subject hints, with optional scoped reuse of verified corrections."""
import copy
import hashlib
import json
import sqlite3

from config.loader import load_yaml
from config.settings import settings
from file_utils import read_json
from review_queue import CONTEXT_FIELDS, item_id, proposed
from subject_candidates import collect, clean_index
from subject_policy import SubjectPolicy
from subject_suggestions import SubjectSuggestions
from subject_feedback_reuse import load as load_feedback, suggest as feedback_suggestion

POLICY='subject_hints_v1'


def attach(lessons, items, ctx, *, engine=None, feedback=None, automatic=None):
    result=copy.deepcopy(lessons)
    if engine is None:
        try:
            config=read_json(settings.CONFIG_DIR/'subject_proposals.json')
            if not config.get('enabled'): return result
            if automatic is None:
                automatic=config.get('automatic_verified_spelling',False) is True
            pairs=read_json(settings.BASE_DIR/config['pairs'])
            index,_=clean_index(collect(ctx.store.path,load_yaml(settings.SWAPS_FILE,default={})))
            engine=SubjectSuggestions(SubjectPolicy(index,pairs))
            feedback=load_feedback(ctx.store.path)
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as error:
            print(f'Подсказки предметов недоступны: {error}')
            return result
    snapshot=dict(targets=engine.targets,aliases=engine.aliases,policy=engine.policy.inventory())
    feedback=feedback or {}
    snapshot['feedback']=[dict(scope=list(k),records=v) for k,v in sorted(feedback.items())]
    sha=hashlib.sha256(json.dumps(snapshot,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    indexed={}
    for row in result:
        context={k:str(row[k]) for k in CONTEXT_FIELDS}
        indexed.setdefault(item_id(row['raw_cell'],context),[]).append(row)
    queue={i['id']:i for i in items}
    cache={}
    for ident,rows in indexed.items():
        item=queue.get(ident)
        if any(r.get('review_status')=='confirmed' for r in rows): continue
        if item and ('conflicting_confirmations' in item['reasons'] or item.get('status')!='pending'): continue
        hints=[]
        automatic_steps=[]
        before=proposed(rows)
        for row in rows:
            subject=row.get('subject')
            if not subject: continue
            if subject not in cache: cache[subject]=engine.suggest(subject)
            hint=cache[subject]
            transferred=feedback_suggestion(feedback,subject,row)
            if transferred is not None:
                # Pair-level explicit decisions remain authoritative; contradictions block hints.
                if hint['status'] in ('confirmed_name','confirmed_correction','confirmation_conflict'):
                    if {c['subject'] for c in hint['candidates']} != {c['subject'] for c in transferred['candidates']}:
                        transferred=dict(transferred,status='feedback_conflict',candidates=[])
                if any(frozenset((subject,c['subject'])) in engine.policy.distinct for c in transferred['candidates']):
                    transferred=dict(transferred,status='feedback_conflict',candidates=[])
                hint=transferred
                if hint['status']=='feedback_conflict':
                    row['subject_proposal']=json.dumps(dict(hint,policy=POLICY,snapshot_sha256=sha),ensure_ascii=False)
            if hint['status'] not in ('review_suggestion','confirmed_correction','feedback_conflict'): continue
            if automatic:
                from verified_subject_reuse import choose
                selected=choose(feedback,subject,row,engine.policy)
                if (selected and hint['status']!='feedback_conflict'
                    and {c['subject'] for c in hint['candidates']}=={selected['subject']}):
                    evidence=dict(selected,automatic_application=True,part=row.get('part',0),
                                  subgroup=row.get('subgroup',0),snapshot_sha256=sha,
                                  candidates=[dict(subject=selected['subject'])],
                                  previous_parse_source=row.get('parse_source'))
                    row['subject']=selected['subject']
                    row['subject_proposal']=json.dumps(evidence,ensure_ascii=False)
                    row['suggested_subject']=selected['subject']
                    rules=[r for r in row.get('automatic_review_rule','').split(';') if r]
                    row['automatic_review_rule']=';'.join(dict.fromkeys(rules+[selected['policy']]))
                    ids=json.loads(row.get('prior_confirmation_ids') or '[]')
                    row['prior_confirmation_ids']=json.dumps(sorted(set(ids+selected['confirmation_ids'])))
                    automatic_steps.append(evidence)
                    continue
            hint=dict(hint,policy=POLICY,snapshot_sha256=sha,part=row.get('part',0),subgroup=row.get('subgroup',0))
            row['subject_proposal']=json.dumps(hint,ensure_ascii=False)
            row['suggested_subject']=' | '.join(c['subject'] for c in hint['candidates'])
            hints.append(hint)
        if automatic_steps:
            if item:
                item['decision']['lessons']=proposed(rows)
                item.setdefault('automatic_steps',[]).extend(automatic_steps)
                if not hints:
                    item['reasons']=[r for r in item['reasons'] if r!='subject_suggestion']
                    item.pop('subject_proposals',None)
                    if not item['reasons']:
                        items.remove(item)
                        item=None
            if item is None and not hints:
                for row in rows:
                    row['review_status']='parsed'
        if not hints: continue
        for row in rows: row['review_status']='needs_review'
        if item is None:
            row=rows[0]
            item=dict(id=ident,status='pending',raw_cell=row['raw_cell'],
                context={k:str(row[k]) for k in CONTEXT_FIELDS},reasons=[],conflicting_correction_ids=[],
                parser_output=before,decision=dict(lessons=proposed(rows),reviewer='',evidence=''))
            if automatic_steps: item['automatic_steps']=automatic_steps
            items.append(item)
        item['reasons']=sorted(set(item['reasons'])|{'subject_suggestion'})
        item['subject_proposals']=hints
    return result
