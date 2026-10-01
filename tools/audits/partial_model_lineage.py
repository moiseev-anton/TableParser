"""Inspect inherited classifiers and isolate changed heads without training."""
import argparse
from pathlib import Path
import joblib
from extraction_v2 import predict_joint
from file_utils import read_json, save_json, digest


def audit(output):
    root=Path('data/extraction_ml')
    paths=dict(production=root/'markers_v4_02/model.joblib',
               ancestor=root/'names_v3_05/model.joblib',
               experiment=root/'partial_v1_2026-09-21/with_partial.joblib')
    models={k:joblib.load(p) for k,p in paths.items()}
    current=models['production']; ancestor=models['ancestor']; experiment=models['experiment']
    equality={f:joblib.hash(h)==joblib.hash(ancestor['heads'][f]) for f,h in current['heads'].items()}
    rows=read_json(root/'partial_v1_2026-09-21/predictions.json')
    variants={f:dict(current['heads'],**{f:experiment['heads'][f]}) for f in ('subject','teacher','classroom')}
    changes=[]
    def signature(spans): return {(s['field'],s['start'],s['end']) for s in spans}
    for row in rows:
        before=signature(row['production_spans'])
        for field,heads in variants.items():
            spans=predict_joint(row['raw_cell'],current['vectorizer'],heads)
            if signature(spans)!=before:
                changes.append(dict(id=row['id'],raw_cell=row['raw_cell'],changed_head=field,
                                    expected=row['expected_spans'],before=row['production_spans'],after=spans))
    manifests={name:read_json(root/name/'training_manifest.json') for name in ('names_v3_05','markers_v4_02')}
    keys={name:{(r['raw_cell'],str(r['spans'])) for r in rows} for name,rows in manifests.items()}
    summary=dict(heads_equal_to_names_v3_05=equality,
                 same_vectorizer=joblib.hash(current['vectorizer'])==joblib.hash(ancestor['vectorizer']),
                 training_rows={k:len(v) for k,v in manifests.items()},
                 removed_or_relabelled=len(keys['names_v3_05']-keys['markers_v4_02']),
                 added_or_relabelled=len(keys['markers_v4_02']-keys['names_v3_05']),
                 single_head_changes=len(changes),input_sha256={k:digest(p) for k,p in paths.items()},
                 limitations=['Head substitution isolates which classifiers alter decoding; it does not prove which training rows caused it.',
                              'No weights were trained or activated.'])
    output.mkdir(parents=True,exist_ok=False)
    save_json(output/'summary.json',summary); save_json(output/'head_changes.json',changes)
    print(summary)
    print([(r['raw_cell'],r['changed_head']) for r in changes])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    audit(cli.parse_args().output)
