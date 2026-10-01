"""Read explicit subject feedback; keep occurrence scope and revocations."""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from config.settings import settings
from file_utils import save_json


def classify(proposals, lessons):
    result=[]
    for raw in proposals:
        hint=json.loads(raw) if isinstance(raw,str) else raw
        slot=(hint.get('part',0),hint.get('subgroup',0))
        matches=[r for r in lessons if (r.get('part',0),r.get('subgroup',0))==slot]
        original=hint.get('original')
        candidates=[c['subject'] for c in hint.get('candidates',[])]
        final=matches[0].get('subject') if len(matches)==1 else None
        status=('unresolved_structure' if not final or not original else
                'kept_original' if final==original else
                'accepted_candidate' if final in candidates else 'custom_correction')
        result.append(dict(original=original,final=final,candidates=candidates,status=status,
            part=slot[0],subgroup=slot[1],policy=hint.get('policy'),snapshot_sha256=hint.get('snapshot_sha256'),
            global_alias=False))
    return result


def extract(evidence, lessons):
    # These fields are appended by csv_review, after the free-form owner comment.
    if not evidence.startswith('CSV review '): return []
    marker='; subject_feedback='
    if marker in evidence:
        return json.loads(evidence.rsplit(marker,1)[1])
    marker='; subject_proposals='
    if marker not in evidence: return []
    return classify(json.loads(evidence.rsplit(marker,1)[1]),lessons)


def export(db_path, output):
    rows=[]
    errors=[]
    with closing(sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        records=db.execute('SELECT * FROM confirmed_corrections WHERE id NOT IN '
                           '(SELECT correction_id FROM correction_revocations) ORDER BY id').fetchall()
        for record in records:
            try:
                feedback=extract(record['evidence'],json.loads(record['output']))
            except (ValueError,KeyError,TypeError) as error:
                errors.append(dict(confirmation_id=record['id'],error=str(error)))
                continue
            for item in feedback:
                rows.append(dict(item,confirmation_id=record['id'],context=json.loads(record['context']),
                                 raw_cell=record['raw_cell'],confirmed_at=record['confirmed_at']))
    # Preserve all source IDs but do not count repeated imports as new observations.
    unique={}
    for row in rows:
        key=json.dumps({k:v for k,v in row.items() if k not in ('confirmation_id','confirmed_at')},sort_keys=True)
        if key not in unique: unique[key]=dict(row,confirmation_ids=[])
        unique[key]['confirmation_ids'].append(row['confirmation_id'])
    rows=list(unique.values())
    summary=dict(examples=len(rows),statuses=dict(Counter(r['status'] for r in rows)),errors=errors,
                 automatic_application=False,limitations=[
        'Kept original is a scoped decision, not a global prohibition or proof of candidate error.',
        'Changed structure can prevent matching by part/subgroup; unresolved examples must not train identity.',
        'Repeated groups and raw strings are dependent observations, not independent validation.'])
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'feedback.json',rows)
    save_json(output/'summary.json',summary)
    print(summary)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args()
    export(settings.KNOWLEDGE_DB,args.output)
