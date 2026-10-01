"""Compare current parsing to active owner decisions, separating value differences from structure."""
import argparse
import json
import sqlite3
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from config.settings import settings
from container import build
from file_utils import save_json, digest
from parsers import parse_lesson_cell
from verified_warning_reuse import values


def signature(rows):
    return sorted([values(r) for r in rows], key=lambda r: json.dumps(r, sort_keys=True))


def compare(raw, actual, expected):
    if signature(actual) == signature(expected):
        return dict(category='same_values', differences=[])
    slots = lambda rows: sorted((r.get('part',0),r.get('subgroup',0)) for r in rows)
    if slots(actual) != slots(expected) or len(set(slots(actual))) != len(actual):
        return dict(category='structure_requires_review', differences=[])
    by_slot = {(r.get('part',0),r.get('subgroup',0)):r for r in expected}
    differences=[]
    for row in actual:
        slot=(row.get('part',0),row.get('subgroup',0))
        old=by_slot[slot]
        for field in ('subject','teacher','classroom','annotations'):
            before,after=values(row)[field],values(old)[field]
            if before!=after:
                differences.append(dict(part=slot[0],subgroup=slot[1],field=field,current=before,confirmed=after,
                    literal_current=isinstance(before,str) and bool(before) and before in raw,
                    literal_confirmed=isinstance(after,str) and bool(after) and after in raw))
    if any(d['field']=='annotations' for d in differences):
        category='annotation_requires_review'
    elif all(d['literal_current'] and not d['literal_confirmed'] for d in differences):
        category='canonical_value_difference_candidate'
    else:
        category='boundary_or_value_requires_review'
    return dict(category=category,differences=differences)


def audit(output):
    with tempfile.TemporaryDirectory() as tmp:
        copied=Path(tmp)/'knowledge.sqlite3'
        with closing(sqlite3.connect(settings.KNOWLEDGE_DB.resolve().as_uri()+'?mode=ro',uri=True)) as source:
            with closing(sqlite3.connect(copied)) as destination: source.backup(destination)
        with closing(sqlite3.connect(copied)) as db:
            records=[dict(id=r[0],raw_cell=r[1],context=json.loads(r[2]),output=json.loads(r[3])) for r in db.execute(
                'SELECT id,raw_cell,context,output FROM confirmed_corrections WHERE id NOT IN '
                '(SELECT correction_id FROM correction_revocations)')]
        grouped=defaultdict(list)
        for r in records:
            grouped[r['raw_cell'],json.dumps(signature(r['output']),sort_keys=True)].append(r)
        ctx=build(settings.API_BASE_URL,db_path=copied)
        cases=[]
        for (raw,_),refs in sorted(grouped.items()):
            expected=refs[0]['output']
            actual=parse_lesson_cell(raw,**ctx.parser_context)
            cases.append(dict(raw_cell=raw,current=actual,expected=expected,sources=refs,
                              **compare(raw,actual,expected)))
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'cases.json',cases)
    summary=dict(confirmations=len(records),unique_raw=len({r['raw_cell'] for r in records}),
        raw_output_variants=len(cases),categories=dict(Counter(r['category'] for r in cases)),
        changed_fields=dict(Counter(d['field'] for r in cases for d in r['differences'])),
        code_sha256={str(p):digest(p) for p in [Path(__file__),settings.BASE_DIR/'parsers.py',settings.BASE_DIR/'lesson_annotations.py']},
        limitations=['Current parser with current local catalogs; no memory override, identity resolver or ML prefill.',
            'Canonical-value category is triage, not proof of correct character boundaries.',
            'Full annotation objects compared; cosmetic differences can require inspection.',
            'Equivalent values deduplicated independently of diagnostics and lesson ordering.',
            'All source IDs and contexts retained; multiple outputs for a raw string remain separate variants.',
            'Familiar owner-reviewed cases, not an independent test or training set. No production writes.'])
    save_json(output/'summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    audit(cli.parse_args().output)
