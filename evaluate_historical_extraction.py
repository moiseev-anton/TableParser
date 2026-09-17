"""Known historical extraction examples with real catalogs, no expected-value hints."""
import argparse
import io
import json
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from config.settings import settings
from container import build
from csv_extraction_proposals import load_predictor, prefill
from parsers import parse_lesson_cell, TEACHER_SWAPS
from prospective_extraction import digest
from review_queue import process_lessons


def values(rows, kinds=None):
    result=[]
    for i,row in enumerate(rows):
        result.append(dict({k:row.get(k) for k in ('subject','teacher','classroom')},
            part=row.get('part',0), subgroup=row.get('subgroup',0),
            annotation_kinds=sorted(kinds[i] if kinds is not None else
                                    [a['kind'] for a in row.get('annotations',[])])))
    return sorted(result,key=lambda r:json.dumps(r,sort_keys=True,ensure_ascii=False))


def run(output):
    output.mkdir(parents=True,exist_ok=False)
    fixture=settings.BASE_DIR/'tests/fixtures/reported_lesson_cases.json'
    cases=json.loads(fixture.read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory() as temp:
        snapshot=Path(temp)/'knowledge.sqlite3'
        with closing(sqlite3.connect(settings.KNOWLEDGE_DB.resolve().as_uri()+'?mode=ro',uri=True)) as src:
            with closing(sqlite3.connect(snapshot)) as dst: src.backup(dst)
        ctx=build(settings.API_BASE_URL,db_path=snapshot)
        # Identity cannot use invented dates/groups. This store only classifies extraction warnings.
        ctx.store=SimpleNamespace(lookup_applicable=lambda raw,context:dict(status='missing',correction_ids=[]))
        predict,sha=load_predictor(settings.CONFIG_DIR/'extraction_proposals.json')
        if predict is None: raise ValueError('Extraction proposals disabled')
        results=[]
        for case in cases:
            raw=case['raw_cell']
            parsed=parse_lesson_cell(raw,**ctx.parser_context)
            rows=[dict(row,raw_cell=raw,sheet_name='',group='',date='',lesson_number='') for row in parsed]
            reviewed,items=process_lessons(rows,ctx)
            with redirect_stdout(io.StringIO()):
                final=prefill(reviewed,items,ctx,predict=predict,model_sha256=sha)
            expected=values(case['expected'],case['annotation_kinds'])
            policy_expected=values([dict(r,teacher=TEACHER_SWAPS.get(r.get('teacher'),r.get('teacher')))
                                    for r in case['expected']],case['annotation_kinds'])
            results.append(dict(id=case['id'],raw_cell=raw,expected=expected,
                parser=values(parsed),final=values(final),parser_match=values(parsed)==expected,
                final_match=values(final)==expected,review_reasons=[i['reasons'] for i in items],
                matches_after_explicit_teacher_swaps=values(final)==policy_expected,
                extraction=[i.get('extraction_proposal') for i in items],
                identity_status='skipped_missing_real_context'))
        summary=dict(cases=len(results),parser_matches=sum(r['parser_match'] for r in results),
            final_matches=sum(r['final_match'] for r in results),
            regressions=sum(r['parser_match'] and not r['final_match'] for r in results),
            fixes=sum(not r['parser_match'] and r['final_match'] for r in results),
            matches_after_explicit_teacher_swaps=sum(r['matches_after_explicit_teacher_swaps'] for r in results),
            extraction_status=dict(Counter((p or {}).get('status','unchanged_or_ineligible')
                for r in results for p in r['extraction'])),
            input_sha256={str(fixture):digest(fixture)},model_sha256=sha,
            limitations=['Known development cases, not independent accuracy.',
                'Current parser and accumulated catalog; no expected subjects or rooms injected.',
                'No real date/group in fixtures: historical identity deliberately skipped.',
                'Annotation kinds scored; canonical annotation wording not scored.',
                'Current parser replay, not reconstruction of old parser failures.'])
    for name,data in [('cases.json',results),('summary.json',summary)]:
        (output/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    run(cli.parse_args().output)
