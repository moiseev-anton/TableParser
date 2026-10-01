"""Find reviews that postdate confirmations; replay new dates on a disposable DB copy."""
import argparse
import json
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from config.settings import settings
from container import build
from file_utils import read_json, save_json
from tools.audits.subject_automatic_replay import run_time


def earlier_support(records, item, cutoff):
    from datetime import datetime
    return [r for r in records if r['raw_cell'] == item['raw_cell']
            and all(str(r['context'].get(k, '')) == str(item['context'].get(k, ''))
                    for k in ('sheet_name', 'group'))
            and datetime.fromisoformat(r['confirmed_at']) < cutoff
            and (not r['revoked_at'] or datetime.fromisoformat(r['revoked_at']) > cutoff)]


def replay(raw, context, ctx):
    from parsers import parse_lesson_cell
    from teacher_catalog_format import canonicalize
    from review_queue import process_lessons
    from verified_teacher_reuse import reuse as teachers
    from verified_warning_reuse import reuse as warnings
    from verified_classroom_reuse import reuse as classrooms
    from repeated_confirmations import prefill_repeated_confirmations
    from csv_extraction_proposals import prefill as extraction
    from teacher_advisor import attach_teacher_suggestions
    from csv_teacher_proposals import prefill_teacher_proposals
    from classroom_proposals import prefill as classroom_proposals
    from csv_subject_proposals import attach as subjects
    rows = [dict(r, **context, raw_cell=raw) for r in parse_lesson_cell(raw, **ctx.parser_context)]
    rows = canonicalize(rows, ctx.teacher_service.repo if ctx.teacher_service else None)
    rows, items = process_lessons(rows, ctx)
    for stage in (teachers, warnings, classrooms):
        rows, items = stage(rows, items, ctx)
    rows = prefill_repeated_confirmations(rows, items, ctx)
    rows = extraction(rows, items, ctx)
    attach_teacher_suggestions(items, ctx)
    rows = prefill_teacher_proposals(rows, items, ctx)
    rows = classroom_proposals(rows, items, ctx)
    rows = subjects(rows, items, ctx)
    return rows, items


def report(reviews, db_path, output):
    with tempfile.TemporaryDirectory() as tmp:
        copied = Path(tmp) / 'knowledge.sqlite3'
        with closing(sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(copied)) as target:
                source.backup(target)
        with closing(sqlite3.connect(copied)) as db:
            db.row_factory = sqlite3.Row
            records = [dict(r) for r in db.execute('SELECT c.*, r.revoked_at FROM confirmed_corrections c '
                'LEFT JOIN correction_revocations r ON c.id=r.correction_id')]
        for record in records:
            record['context'] = json.loads(record['context'])
            record['output'] = json.loads(record['output'])
        repeats, runs = [], []
        for folder in sorted(p for p in reviews.iterdir() if p.is_dir()):
            cutoff = run_time(folder.name)
            count = 0
            for path in sorted(folder.glob('*.json')):
                if path.name == 'run.json':
                    continue
                item = read_json(path)
                count += 1
                support = earlier_support(records, item, cutoff)
                if support:
                    repeats.append(dict(run=folder.name, id=item['id'], raw_cell=item['raw_cell'],
                        context=item['context'], reasons=item['reasons'], earlier_ids=[r['id'] for r in support]))
            runs.append(dict(run=folder.name, queued=count))
        selected = {(r['raw_cell'], r['context']['sheet_name'], r['context']['group']): r for r in repeats}
        # Later than every stored confirmation and source occurrence: no exact-date memory hit.
        dates = [date.fromisoformat(r['context']['date']) for r in repeats]
        dates += [date.fromisoformat(r['context']['date']) for r in records if r['context'].get('date')]
        new_date = (max(dates, default=date.today()) + timedelta(days=1)).isoformat()
        ctx = build(settings.API_BASE_URL, db_path=copied)
        cases = []
        from verified_warning_reuse import values
        from knowledge_store import encode
        def signature(rows):
            return encode(sorted([values(r) for r in rows], key=encode))
        for (raw, sheet, group), item in selected.items():
            context = dict(item['context'], date=new_date)
            rows, items = replay(raw, context, ctx)
            references = [r for r in records if not r['revoked_at'] and r['raw_cell'] == raw
                and r['context'].get('sheet_name') == sheet and r['context'].get('group') == group]
            expected = {signature(r['output']) for r in references}
            cases.append(dict(raw_cell=raw, context=context, remaining_reasons=sorted({s for i in items for s in i['reasons']}),
                current=rows, reference_ids=[r['id'] for r in references],
                evaluation='matches_active_confirmations' if expected == {signature(rows)} else
                           'no_active_reference' if not expected else 'conflicting_references' if len(expected)>1 else 'differs',
                automatic_rules=sorted({r.get('automatic_review_rule', '') for r in rows} - {''})))
    summary = dict(runs=len(runs), repeat_appearances=len(repeats), unique_raw_groups=len(selected),
        historical_reasons=dict(Counter(s for r in repeats for s in r['reasons'])),
        replay_remaining=sum(bool(c['remaining_reasons']) for c in cases),
        replay_evaluation=dict(Counter(c['evaluation'] for c in cases)), latest_runs=runs[-3:],
        limitations=['Repeated means same raw text, sheet and group, with confirmation available before the run.',
            'Run folder time is Europe/Moscow (UTC+3); revoked confirmations are evaluated as of that time.',
            'Replay uses current code, catalogs and active confirmations on a new lesson date, not historical model versions.',
            'Agreement with reused confirmations is a consistency check, not independent accuracy evidence.',
            'Same subject/teacher with a different raw text is outside this exact-repeat audit.',
            'Production CSV, queues, models and database were not modified.'])
    output.mkdir(parents=True, exist_ok=False)
    save_json(output/'summary.json', summary)
    save_json(output/'repeats.json', repeats)
    save_json(output/'replay.json', cases)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--reviews', type=Path, default=settings.DATA_DIR/'review')
    cli.add_argument('--db', type=Path, default=settings.KNOWLEDGE_DB)
    cli.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    report(args.reviews, args.db, args.output)
