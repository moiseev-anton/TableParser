"""Prepare a small diagnostic subject-pair review; never applies aliases."""
import argparse
import hashlib
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from config.settings import settings
from file_utils import read_json, save_json, digest


def select(rows, per_type=4):
    buckets=defaultdict(list)
    seen=set()
    for row in rows:
        for candidate in row['candidates']:
            pair=tuple(sorted((row['query'],candidate['subject'])))
            if pair[0]==pair[1] or pair in seen: continue
            seen.add(pair)
            ident=hashlib.sha256(json.dumps(pair,ensure_ascii=False).encode()).hexdigest()[:16]
            buckets[candidate['basis']].append(dict(id=ident,left=pair[0],right=pair[1],
                                                   basis=candidate['basis']))
    # Stable hash ordering avoids selecting only the first alphabetical subjects.
    return [p for basis in sorted(buckets) for p in sorted(buckets[basis],key=lambda p:p['id'])[:per_type]]


def examples(db, entry):
    result=[]
    for variant in entry['variants']:
        evidence=variant['evidence']
        for kind,table in [('confirmations','confirmed_corrections'),('observations','observations')]:
            for ident in evidence.get(kind,[])[:2]:
                row=db.execute(f'SELECT raw_cell,context,output FROM {table} WHERE id=?',(ident,)).fetchone()
                if row:
                    result.append(dict(source=kind,id=ident,original_subject=variant['original'],
                        raw_cell=row[0],context=json.loads(row[1]),lessons=json.loads(row[2])))
                if len(result)>=3: return result
    return result


def prepare(source, output, db_path):
    inventory=read_json(source/'inventory.json')
    pairs=select(read_json(source/'candidates.json'))
    with closing(sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        for pair in pairs:
            pair['examples']={side:examples(db,inventory[pair[side]]) for side in ('left','right')}
            pair['decision']=dict(relation='',preferred_subject='',comment='')
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'pairs.json',pairs)
    save_json(output/'manifest.json',dict(count=len(pairs),input_sha256={p.name:digest(p)
        for p in (source/'inventory.json',source/'candidates.json')},
        purpose='diagnostic_development',automatic_application=False,
        limitations=['Stratified known examples, not independent accuracy.',
                     'Explicit aliases are prior evidence, not blind evaluation.',
                     'Pair equivalence does not establish transitive or global equivalence.']))
    lines=['# Проверка названий предметов','',
        'Можно ответить в чате по номерам или заполнить decision в pairs.json.',
        'relation: same — один предмет, different — разные, unsure — недостаточно данных.',
        'preferred_subject: предпочтительное название только для same; можно оставить пустым.',
        'comment необязателен. Разные коды или группы не доказывают различие либо совпадение.',
        'Это разметка диагностических примеров: изменения в расписание и справочник не применяются.','']
    for number,pair in enumerate(pairs,1):
        pair_lines=[f'## {number}. {pair["id"]}','',f'А: {pair["left"]}',f'Б: {pair["right"]}',
                    f'Основание отбора: {pair["basis"]}.','']
        for side,label in [('left','А'),('right','Б')]:
            for example in pair['examples'][side][:1]:
                pair_lines += [f'{label}, пример ({example["source"]} #{example["id"]}):',
                    json.dumps(example['context'],ensure_ascii=False),example['raw_cell'],'']
        lines.extend(pair_lines)
    (output/'README.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(f'Prepared {len(pairs)} pairs: {output}')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source',type=Path,required=True)
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args()
    prepare(args.source,args.output,settings.KNOWLEDGE_DB)
