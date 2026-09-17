"""Temporal replay of saved review demand; no production or knowledge mutations."""
import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools.audits.audit_confirmations import business, encoded, CONTEXT
from file_utils import read_json, save_json
from file_utils import digest


def active(row, when):
    return datetime.fromisoformat(row['confirmed_at']) < when and (
        not row['revoked_at'] or datetime.fromisoformat(row['revoked_at']) > when)


def propose(records, raw, context, when, minimum_days):
    eligible = [r for r in records if r['raw_cell']==raw and active(r,when)
                and all(str(r['context'].get(k,''))==str(context[k]) for k in ('sheet_name','group'))]
    # Explicitly applicable confirmations already solve this occurrence; no new savings.
    if any(all(str(context.get(k,''))==str(v) for k,v in r['context'].items()) for r in eligible):
        return dict(status='already_scoped')
    if not eligible:
        return dict(status='no_history')
    if len({encoded(business(r['output'])) for r in eligible}) != 1:
        return dict(status='conflict',ids=[r['id'] for r in eligible])
    if len(eligible[0]['output']) != 1:
        return dict(status='structure_unsupported')
    days = {datetime.fromisoformat(r['confirmed_at']).astimezone(timezone(timedelta(hours=3))).date()
            for r in eligible}
    lesson_dates = {r['context'].get('date') for r in eligible} - {None}
    if len(days)<minimum_days or len(lesson_dates)<minimum_days:
        return dict(status='insufficient_repetition')
    return dict(status='proposal',lessons=business(eligible[0]['output']),
                ids=[r['id'] for r in eligible],review_days=len(days),lesson_dates=len(lesson_dates))


def truth(records, raw, context, when, now):
    matched = [r for r in records if r['raw_cell']==raw and r['context']==context
               and active(r,now) and datetime.fromisoformat(r['confirmed_at'])>=when]
    outputs = {encoded(business(r['output'])) for r in matched}
    return json.loads(next(iter(outputs))) if len(outputs)==1 else None


def run(db_path, reviews, output):
    now=datetime.now(timezone.utc)
    with sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row
        records=[dict(r) for r in db.execute('SELECT c.*,r.revoked_at FROM confirmed_corrections c '
            'LEFT JOIN correction_revocations r ON r.correction_id=c.id ORDER BY c.id')]
    for r in records:
        for key in ('context','output'): r[key]=json.loads(r[key])
    cases,hashes=[],{}
    for path in sorted(reviews.glob('*/run.json')):
        when=datetime.strptime(path.parent.name,'%Y-%m-%d_%H-%M-%S-%f').replace(tzinfo=timezone(timedelta(hours=3)))
        if when>now: continue
        hashes[str(path.resolve())]=digest(path)
        groups=defaultdict(list)
        for row in read_json(path)['final_output']:
            groups[(row['raw_cell'],tuple(str(row[k]) for k in CONTEXT))].append(row)
        for (raw,ctx),rows in groups.items():
            if not any(r.get('review_status')=='needs_review' for r in rows): continue
            context=dict(zip(CONTEXT,ctx))
            gold=truth(records,raw,context,when,now)
            policies={}
            for days in (1,2):
                p=propose(records,raw,context,when,days)
                if p['status']=='proposal':
                    p['verdict']='unverified' if gold is None else 'match' if gold==p['lessons'] else 'mismatch'
                    baseline=business(rows)
                    p['changed_fields']=[f for f in ('subject','teacher','classroom','part','subgroup','annotations')
                        if [r[f] for r in baseline]!=[r[f] for r in p['lessons']]]
                policies[str(days)]=p
            cases.append(dict(run=path.parent.name,at=when.isoformat(),raw_cell=raw,context=context,
                              later_confirmed=gold,policies=policies))
    def counts(rows, policy):
        result=Counter(r['policies'][policy]['status'] for r in rows)
        result.update('proposal_'+r['policies'][policy]['verdict'] for r in rows if r['policies'][policy]['status']=='proposal')
        return dict(result)
    unique={}
    for row in cases:
        unique.setdefault((row['raw_cell'],encoded(row['context'])),row)
    summary=dict(evaluated_at=now.isoformat(),saved_runs=len(hashes),review_appearances=len(cases),
        unique_review_occurrences=len(unique),
        policies={p:dict(all_appearances=counts(cases,p),first_occurrence_only=counts(unique.values(),p)) for p in ('1','2')},
        input_sha256=hashes,automatic_application=False,
        limitations=['Exploratory exact-raw/group transfer policies, chosen after inventory; not independent validation.',
            'Saved review demand only; changing parser versions and catalogs are not replayed.',
            'Later active explicit decisions are evaluation labels only, never prediction inputs.',
            'Unverified proposals are not successes; matching a human decision does not prove external truth.',
            'Whole-cell transfer is a diagnostic upper bound, not a production field-level policy.',
            'First-occurrence counts avoid counting repeated exports as independent lessons.'])
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'records.json',records)
    summary['records_sha256']=digest(output/'records.json')
    summary['code_sha256']=digest(Path(__file__))
    save_json(output/'summary.json',summary)
    save_json(output/'cases.json',cases)
    print(json.dumps(summary['policies'],ensure_ascii=False))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',type=Path,default=Path('data/knowledge.sqlite3'))
    p.add_argument('--reviews',type=Path,default=Path('data/review'))
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(); run(a.db,a.reviews,a.output)


if __name__ == '__main__':
    main()
