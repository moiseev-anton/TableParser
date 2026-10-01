"""Compare current structural parsing with saved values, without model training."""
import argparse
import json
import sqlite3
from collections import Counter,defaultdict
from contextlib import closing
from pathlib import Path

from config.settings import settings
from container import build
from file_utils import read_json,save_json,digest
from parsers import parse_lesson_cell
from structural_review import tags


def structure(rows):
    return sorted((int(r.get('part') or 0),int(r.get('subgroup') or 0)) for r in rows)


def values(rows):
    fields=('part','subgroup','subject','teacher','classroom')
    return sorted([tuple(str(r.get(f) or (0 if f in ('part','subgroup') else '')) for f in fields)
                   for r in rows])


def audit(source,output):
    selected={r['raw_cell'] for r in read_json(source) if r['reason']=='outside_single_lesson_runtime'}
    ctx=build(settings.API_BASE_URL)
    grouped=defaultdict(list)
    paths=sorted((settings.DATA_DIR/'review').glob('*/run.json'))
    for path in paths:
        cells=defaultdict(list)
        for row in read_json(path)['final_output']:
            if row['raw_cell'] not in selected: continue
            key=(row['raw_cell'],tuple(str(row[k]) for k in ('sheet_name','group','date','lesson_number')))
            cells[key].append(row)
        for (raw,context),rows in cells.items():
            grouped[raw].append(dict(kind='saved_result',run=str(path),context=context,lessons=rows))
    with closing(sqlite3.connect(settings.KNOWLEDGE_DB.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        for ident,raw,context,lessons in db.execute('SELECT id,raw_cell,context,output FROM confirmed_corrections '
            'WHERE id NOT IN (SELECT correction_id FROM correction_revocations)'):
            if raw in selected:
                grouped[raw].append(dict(kind='confirmed_values',id=ident,context=json.loads(context),lessons=json.loads(lessons)))
    cases=[]
    for raw in sorted(selected):
        sources=grouped[raw]
        preferred=[s for s in sources if s['kind']=='confirmed_values'] or sources
        current=parse_lesson_cell(raw,**ctx.parser_context)
        structures={tuple(structure(s['lessons'])) for s in preferred}
        if len(structures)!=1:
            status='conflicting_reference_structure'
        elif tuple(structure(current))!=next(iter(structures)):
            status='structure_disagreement'
        elif any(values(current)==values(s['lessons']) for s in preferred):
            status='same_structure_and_values'
        else:
            status='same_slots_value_or_assignment_difference'
        cases.append(dict(raw_cell=raw,status=status,
                          reference_kind=preferred[0]['kind'],current=current,
                          tags=sorted(tags(raw,current)),sources=preferred,
                          training_eligible=False))
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'cases.json',cases)
    summary=dict(cases=len(cases),statuses=dict(Counter(r['status'] for r in cases)),
                 tags=dict(Counter(t for r in cases for t in r['tags'])),
                 references=dict(Counter(r['reference_kind'] for r in cases)),
                 input_sha256={str(source):digest(source),**{str(p):digest(p) for p in paths}},
                 limitations=['Saved results are not independent human structural labels.',
                              'Slot equality alone does not establish correct entity assignment.',
                              'Annotation differences are outside this structural comparison.',
                              'Current parser and current local catalogs, not historical replay.',
                              'No CSV, model or confirmation changes.'])
    save_json(output/'summary.json',summary)
    lines=['# Проверка составных строк','',str(summary['statuses']),'']
    for row in cases:
        if row['status']=='same_structure_and_values': continue
        lines.extend(['## '+row['status'],'',row['raw_cell'],'','Текущий разбор:',
                      '```json',json.dumps(row['current'],ensure_ascii=False,indent=2),'```','',
                      'Сохранённый результат:', '```json',
                      json.dumps(row['sources'][0]['lessons'],ensure_ascii=False,indent=2),'```',''])
    (output/'README.md').write_text('\n'.join(lines),encoding='utf-8')
    print({k:v for k,v in summary.items() if k!='input_sha256'})


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source',required=True,type=Path)
    cli.add_argument('--output',required=True,type=Path)
    args=cli.parse_args()
    audit(args.source,args.output)
