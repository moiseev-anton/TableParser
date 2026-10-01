"""Find real extraction disagreements; parser alignment is not human ground truth."""
import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from config.settings import settings
from config.loader import load_yaml
from csv_extraction_proposals import load_predictor
from extraction_value_metrics import value_span
from file_utils import read_json, save_json, digest
from prepare_confirmed_extraction import semantic_output, align_confirmed


def signature(raw, spans):
    return {(s['field'],s['start'],s['end']) for span in spans
            if span['field'] in ('subject','teacher','classroom')
            for s in [value_span(raw,span)]}


def mine(output):
    predict,model_hash=load_predictor(settings.CONFIG_DIR/'extraction_proposals.json')
    if predict is None: raise ValueError('No active extraction model')
    run_paths=sorted((settings.DATA_DIR/'review').glob('*/run.json'))
    run_path=run_paths[-1]
    with closing(sqlite3.connect(settings.KNOWLEDGE_DB.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        confirmed=[dict(id=r[0],raw_cell=r[1],lessons=json.loads(r[2])) for r in db.execute(
            'SELECT id,raw_cell,output FROM confirmed_corrections WHERE id NOT IN '
            '(SELECT correction_id FROM correction_revocations)')]
    pool=defaultdict(list)
    for row in confirmed:
        pool[row['raw_cell']].append(dict(kind='confirmed_values',id=row['id'],lessons=semantic_output(row['lessons'])))
    cells=defaultdict(list)
    for saved in run_paths:
        for row in read_json(saved)['final_output']:
            context=tuple(str(row[k]) for k in ('sheet_name','group','date','lesson_number'))
            cells[(row['raw_cell'],context,str(saved))].append(row)
    for (raw,context,saved),rows in cells.items():
        pool[raw].append(dict(kind='saved_output',context=context,run=saved,lessons=semantic_output([
            {k:r.get(k) for k in ('subject','teacher','classroom','part','subgroup','annotations')} for r in rows])))
    swaps=load_yaml(settings.SWAPS_FILE,default={})
    counts=Counter(); cases=[]; excluded=[]
    for raw,sources in sorted(pool.items()):
        counts['unique_raw']+=1
        trusted=[s for s in sources if s['kind']=='confirmed_values']
        basis=trusted or sources
        variants={json.dumps(s['lessons'],sort_keys=True,ensure_ascii=False) for s in basis}
        if len(variants)!=1:
            excluded.append(dict(raw_cell=raw,reason='different_outputs'))
            counts['different_outputs']+=1; continue
        lessons=json.loads(next(iter(variants)))
        if len(lessons)!=1 or lessons[0].get('part') or lessons[0].get('subgroup') or '/' in raw:
            excluded.append(dict(raw_cell=raw,reason='outside_single_lesson_runtime'))
            counts['outside_single_lesson_runtime']+=1; continue
        spans,issues=align_confirmed(raw,lessons,swaps)
        if issues:
            excluded.append(dict(raw_cell=raw,reason='requires_literal_alignment',issues=issues,
                                 lessons=lessons,spans=spans,sources=sources))
            counts['requires_literal_alignment']+=1; continue
        predicted=predict(raw)
        expected_sig=signature(raw,spans); actual_sig=signature(raw,predicted)
        counts['compared']+=1
        if expected_sig==actual_sig:
            counts['same_entity_boundaries']+=1; continue
        missing=expected_sig-actual_sig; extra=actual_sig-expected_sig
        fields=sorted({s[0] for s in missing|extra})
        cases.append(dict(raw_cell=raw,status='needs_human_boundary_review',
                          comparison_basis='confirmed_values_weak_alignment' if trusted else 'parser_output_weak_alignment',
                          fields=fields,expected_spans=spans,predicted_spans=predicted,
                          sources=sources,training_eligible=False,
                          priority=(0 if trusted else 1,0 if 'teacher' in fields else 1)))
    cases.sort(key=lambda c:(c['priority'],len(c['raw_cell']),c['raw_cell']))
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'candidates.json',cases)
    save_json(output/'excluded.json',excluded)
    summary=dict(counts=dict(counts),disagreements=len(cases),model_sha256=model_hash,
                 latest_run=str(run_path),runs=len(run_paths),input_sha256={str(p):digest(p) for p in run_paths},
                 limitations=['Disagreements are not proven ML errors; reference boundaries are weak.',
                              'Saved outputs may already contain ML proposals; agreement is not independent evidence.',
                              'Only subject/teacher/classroom and runtime-like single lessons compared.',
                              'Canonical corrections absent from raw are excluded, not counted as extraction failures.',
                              'No independent test, automatic training or production changes.'])
    save_json(output/'summary.json',summary)
    lines=['# Реальные расхождения извлечения','',
           'Это кандидаты для проверки, а не доказанные ошибки ML. Ниже первые 10.','']
    for i,row in enumerate(cases[:10],1):
        lines.extend([f'## {i}', '',row['raw_cell'],'', 'Основание: '+row['comparison_basis'], ''])
        for field in ('subject','teacher','classroom'):
            before=[value_span(row['raw_cell'],s)['text'] for s in row['expected_spans'] if s['field']==field]
            after=[value_span(row['raw_cell'],s)['text'] for s in row['predicted_spans'] if s['field']==field]
            lines.append(f'- {field}: текущий разбор {before!r}; ML {after!r}')
        lines.append('')
    (output/'README.md').write_text('\n'.join(lines),encoding='utf-8')
    print({k:v for k,v in summary.items() if k!='input_sha256'})


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    mine(cli.parse_args().output)
