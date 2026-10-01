"""Replay scoped subject reuse over immutable run snapshots, without production writes."""
import argparse
import copy
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path

from config.settings import settings
from csv_subject_proposals import attach
from file_utils import read_json, save_json, digest
from review_queue import CONTEXT_FIELDS, item_id, proposed
from subject_candidates import SubjectIndex
from subject_policy import SubjectPolicy
from subject_suggestions import SubjectSuggestions
from subject_feedback_reuse import load


def run_time(name):
    return datetime.strptime(name,'%Y-%m-%d_%H-%M-%S-%f').replace(
        tzinfo=timezone(timedelta(hours=3)))


def report(output):
    config=read_json(settings.CONFIG_DIR/'subject_proposals.json')
    pairs_path=settings.BASE_DIR/config['pairs']
    # Current explicit restrictions are fixed across replay. No archive discovery.
    engine=SubjectSuggestions(SubjectPolicy(SubjectIndex({},{}),read_json(pairs_path)))
    with closing(sqlite3.connect(settings.KNOWLEDGE_DB.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        truth=[dict(id=r[0],raw=r[1],context=json.loads(r[2]),lessons=json.loads(r[3])) for r in db.execute(
            'SELECT id,raw_cell,context,output FROM confirmed_corrections WHERE id NOT IN '
            '(SELECT correction_id FROM correction_revocations)')]
    runs=[]; hashes={str(pairs_path):digest(pairs_path)}
    for path in sorted((settings.DATA_DIR/'review').glob('*/run.json')):
        try: cutoff=run_time(path.parent.name)
        except ValueError: continue
        rows=read_json(path)['final_output']
        # Limit this audit to cells carrying stored subject suggestions. Their
        # immutable final_output predates owner CSV edits and confirmations.
        ids={item_id(r['raw_cell'],{k:str(r[k]) for k in CONTEXT_FIELDS})
             for r in rows if r.get('subject_proposal')}
        if not ids: continue
        rows=[r for r in rows if item_id(r['raw_cell'],{k:str(r[k]) for k in CONTEXT_FIELDS}) in ids]
        items=[]
        for ident in sorted(ids):
            item_path=path.parent/(ident+'.json')
            item=read_json(item_path)
            cell=[r for r in rows if item_id(r['raw_cell'],{k:str(r[k]) for k in CONTEXT_FIELDS})==ident]
            item.update(status='pending',decision=dict(lessons=proposed(cell),reviewer='',evidence=''))
            items.append(item)
            hashes[str(item_path)]=digest(item_path)
        feedback=load(settings.KNOWLEDGE_DB,as_of=cutoff)
        queue=copy.deepcopy(items)
        after=attach(rows,queue,None,engine=engine,feedback=feedback,automatic=True)
        changed=[]
        for before,new in zip(rows,after):
            if before['subject']==new['subject']: continue
            evidence=json.loads(new['subject_proposal'])
            matches=[r for r in truth if r['raw']==before['raw_cell'] and all(
                str(r['context'].get(k,''))==str(before[k]) for k in CONTEXT_FIELDS)]
            targets={lesson['subject'] for r in matches for lesson in r['lessons']
                     if (lesson.get('part',0),lesson.get('subgroup',0))==
                        (before.get('part',0),before.get('subgroup',0))}
            changed.append(dict(raw_cell=before['raw_cell'],context={k:before[k] for k in CONTEXT_FIELDS},
                                original=before['subject'],subject=new['subject'],
                                confirmation_ids=evidence['confirmation_ids'],
                                evaluation_confirmation_ids=[r['id'] for r in matches],
                                evaluation='agrees' if targets=={new['subject']} else
                                           'unverified' if not targets else 'disagrees_or_conflicts'))
            for field in ('teacher','classroom','annotations','part','subgroup'):
                if before.get(field)!=new.get(field): raise ValueError('Unexpected field change: '+field)
        runs.append(dict(run=path.parent.name,as_of=cutoff.isoformat(),review_before=len(items),
                         review_after=len(queue),changed=changed))
        hashes[str(path)]=digest(path)
    summary=dict(runs=len(runs),changed_rows=sum(len(r['changed']) for r in runs),
                 avoided_reviews=sum(r['review_before']-r['review_after'] for r in runs),
                 evaluation=dict(Counter(c['evaluation'] for r in runs for c in r['changed'])),
                 input_sha256=hashes,automatic_application=False,limitations=[
                     'Replay of saved subject-hint cells only, not a full historical pipeline.',
                     'Historical feedback uses confirmed_at and revoked_at; lesson dates do not control availability.',
                     'Current explicit pair restrictions are fixed; historical versions were not reconstructed.',
                     'Later active owner confirmations are evaluation targets only.',
                     'Few dependent cases; no general accuracy estimate.'])
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'runs.json',runs); save_json(output/'summary.json',summary)
    print({k:v for k,v in summary.items() if k!='input_sha256'})


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',required=True,type=Path)
    report(cli.parse_args().output)
