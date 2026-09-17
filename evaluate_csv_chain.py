"""Diagnostic replay of saved parser failures through the review proposal chain."""
import argparse
import copy
import json
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing, redirect_stdout
import io
from pathlib import Path

from audit_confirmations import business, encoded
from config.settings import settings
from container import build
from csv_extraction_proposals import prefill, load_predictor
from csv_teacher_proposals import prefill_teacher_proposals
from teacher_advisor import TeacherAdvisor, identification_input
from prospective_extraction import digest


def reference(records, item):
    matches = [r for r in records if r['raw_cell'] == item['raw_cell']
               and all(str(item['context'].get(k, '')) == str(v) for k, v in r['context'].items())]
    values = {encoded(business(r['output'])) for r in matches}
    return (json.loads(next(iter(values))) if len(values) == 1 else None,
            'confirmed' if len(values) == 1 else 'conflict' if values else 'unreviewed')


def outcome(before, after, gold):
    if gold is None:
        return 'unverified'
    a, b = business(before) == gold, business(after) == gold
    return 'kept_correct' if a and b else 'regressed' if a else 'fixed' if b else 'still_wrong'


def run(output, *, confirmed_history=False):
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as temp:
        snapshot = Path(temp) / 'knowledge.sqlite3'
        with closing(sqlite3.connect(settings.KNOWLEDGE_DB.resolve().as_uri()+'?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
        with closing(sqlite3.connect(snapshot)) as db:
            db.row_factory = sqlite3.Row
            records = [dict(r) for r in db.execute('SELECT c.* FROM confirmed_corrections c '
                'WHERE NOT EXISTS (SELECT 1 FROM correction_revocations r WHERE r.correction_id=c.id)')]
        for r in records:
            for key in ('context', 'output'):
                r[key] = json.loads(r[key])
        ctx = build(settings.API_BASE_URL, db_path=snapshot)
        predict, model_hash = load_predictor(settings.CONFIG_DIR/'extraction_proposals.json')
        if predict is None:
            raise ValueError('Extraction proposals are disabled')
        pointer = json.loads(settings.TEACHER_MODEL_POINTER.read_text(encoding='utf-8'))
        advisor = TeacherAdvisor(settings.DATA_DIR/'ml'/pointer['directory'],
            {int(r.id): r.short_name for r in ctx.teacher_service.repo.items}, live_catalog=True)
        if confirmed_history:
            from confirmed_teacher_history import read_records
            advisor.confirmation_records = read_records(snapshot)
        cases, seen, hashes = [], set(), {}
        for path in sorted((settings.DATA_DIR/'review').glob('*/*.json')):
            if path.name == 'run.json':
                continue
            saved = json.loads(path.read_text(encoding='utf-8'))
            if not all(k in saved for k in ('parser_output', 'raw_cell', 'context', 'reasons', 'id')):
                continue
            key = encoded([saved['raw_cell'], saved['context'], saved['parser_output'], saved['reasons']])
            if key in seen:
                continue
            seen.add(key)
            hashes[str(path.relative_to(settings.BASE_DIR))] = digest(path)
            item = {k: copy.deepcopy(saved[k]) for k in ('id','raw_cell','context','reasons','parser_output')}
            item.update(status='pending', decision={'lessons': copy.deepcopy(item['parser_output'])})
            rows = [dict(r, **item['context'], raw_cell=item['raw_cell'],
                         review_status='needs_review', parse_source='parser') for r in item['parser_output']]
            with redirect_stdout(io.StringIO()):
                extracted = prefill(rows, [item], ctx, predict=predict, model_sha256=model_hash)
            if (item.get('extraction_proposal', {}).get('status') == 'applied_for_review'
                    or {'unknown_teacher','missing_teacher'} & set(item['reasons'])):
                item['teacher_suggestion'] = advisor.suggest(identification_input(item))
            final = prefill_teacher_proposals(extracted, [item], ctx)
            gold, status = reference(records, item)
            cases.append(dict(source=str(path.relative_to(settings.BASE_DIR)), raw_cell=item['raw_cell'],
                context=item['context'], reference_status=status, expected=gold,
                before=business(rows), extracted=business(extracted), after=business(final),
                outcome=outcome(rows, final, gold),
                changed=business(rows)!=business(final),
                extraction=item.get('extraction_proposal'), identity=item.get('teacher_suggestion'),
                prefill=item.get('csv_teacher_prefill')))
        summary = dict(confirmed_history=confirmed_history, cases=len(cases), outcomes=dict(Counter(r['outcome'] for r in cases)),
            changed_outcomes=dict(Counter(r['outcome'] for r in cases if r['changed'])),
            extraction_status=dict(Counter((r['extraction'] or {}).get('status','unchanged_or_ineligible') for r in cases)),
            combined_proposals=sum(r['extraction'] is not None and r['extraction'].get('status')=='applied_for_review'
                and (r['prefill'] or {}).get('applied',False) for r in cases),
            input_sha256=hashes, extraction_model_sha256=model_hash,
            limitations=['Known reviewed cases, not independent accuracy or temporal replay.',
                'Current catalog and model history; optional confirmation history excludes query occurrence.',
                'Confirmed-history mode uses other current confirmations as features: not an independent holdout.',
                'Starts with saved parser output; explicit and reusable confirmations intentionally bypassed.',
                'Distinct parser versions of the same occurrence remain separate cases.',
                'All proposals remain needs_review; missing or conflicting references are not scored.'])
    for name, data in [('cases.json', cases), ('summary.json', summary)]:
        (output/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k!='input_sha256'},ensure_ascii=False,indent=2))


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    cli.add_argument('--confirmed-history',action='store_true')
    args=cli.parse_args()
    run(args.output,confirmed_history=args.confirmed_history)
