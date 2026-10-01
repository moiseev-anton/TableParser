"""Trace frozen token probabilities and decoder restrictions; no training or activation."""

import argparse
from pathlib import Path
from unittest.mock import patch

import joblib

from extraction_ml import FIELDS, tokens, features, decode
from extraction_review import read_json, save_json
from prospective_extraction import digest
from extraction_v2 import joint_decode


def repeated_transition(previous, current, mask):
    """Diagnostic ablation: remove only the one-span-per-field restriction."""
    for index, (before, after) in enumerate(zip(previous, current)):
        if after == 'I' and before == 'O':
            return None
        if after == 'B':
            mask |= 1 << index
    return mask


def trace(pack, output):
    manifest = read_json(pack / 'manifest.json')
    for name, expected in manifest['files_sha256'].items():
        if digest(pack / name) != expected:
            raise ValueError(f'Frozen pack changed: {name}')
    protocol = read_json(pack / 'protocol_snapshot.json')
    for name, expected in protocol['candidate_sha256'].items():
        if digest(Path(name)) != expected:
            raise ValueError(f'Frozen candidate changed: {name}')
    paths = [Path(p) for p in protocol['candidate_sha256'] if Path(p).name == 'model.joblib']
    if len(paths) != 1:
        raise ValueError('Expected one model')
    model = joblib.load(paths[0])
    result = []
    for case in read_json(pack / 'predictions.json'):
        raw = case['raw_cell']
        parts = tokens(raw)
        matrix = model['vectorizer'].transform(features(raw, parts))
        probabilities = {}
        for field, head in model['heads'].items():
            probabilities[field] = ([{head: 1.0} for _ in parts] if isinstance(head, str) else
                [dict(zip(head.classes_, map(float, values))) for values in head.predict_proba(matrix)])
        labels = {f: [max(p, key=p.get) for p in probabilities[f]] for f in FIELDS}
        current = joint_decode(raw, parts, probabilities)
        if current != case['predicted_spans']:
            raise ValueError('Prediction no longer reproduces frozen result')
        with patch('extraction_v2.transition', repeated_transition):
            repeated = joint_decode(raw, parts, probabilities)
        result.append(dict(id=case['id'], raw_cell=raw, independent_heads=decode(raw, parts, labels),
            current_joint=current, diagnostic_repeated_joint=repeated,
            tokens=[dict(token, probabilities={f: probabilities[f][i] for f in FIELDS})
                    for i, token in enumerate(parts)]))
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'trace.json', result)
    save_json(output / 'metadata.json', dict(pack_manifest_sha256=digest(pack / 'manifest.json'),
        code_sha256=digest(Path(__file__)), training=False, automatic_application=False,
        limitations=['Ablation on already inspected diagnostic cases, not independent validation.',
                     'Relaxing repetition alone is not a production-ready structural decoder.']))
    for row in result:
        if row['current_joint'] != row['diagnostic_repeated_joint']:
            print(row['raw_cell'])
            for key in ('independent_heads', 'current_joint', 'diagnostic_repeated_joint'):
                print(key, [(s['field'], s['text']) for s in row[key]])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--pack', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    trace(args.pack, args.output)
