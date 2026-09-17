"""Freeze an extraction candidate and audit future data without changing production."""

import argparse
import csv
import hashlib
import re
from datetime import datetime
from pathlib import Path

from extraction_ml import normalized_raw
from extraction_review import read_json, save_json
from structural_review import close_to


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def raw_cells(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if 'raw_cell' not in (reader.fieldnames or []):
            raise ValueError(f'Missing raw_cell: {path}')
        result = set()
        for row in reader:
            if None in row or row['raw_cell'] is None:
                raise ValueError(f'Malformed CSV: {path}')
            if row['raw_cell'].strip():
                result.add(row['raw_cell'])
        return result


def freeze(data, model, output):
    root = Path(__file__).resolve().parent
    paths = sorted(data.rglob('schedule_from_google_*.csv'))
    known = set()
    for path in paths:
        known.update(raw_cells(path))
    manifest = model / 'training_manifest.json'
    summary = model / 'summary.json'
    known.update(row['raw_cell'] for row in read_json(manifest))
    known.update(read_json(summary)['excluded_control_raw'])
    # Freeze code as well as weights: a changed decoder is a different candidate.
    candidate_paths = [model / 'model.joblib', manifest, summary] + [root / name for name in
        ('extraction_ml.py', 'extraction_v2.py', 'lesson_annotations.py',
         'structural_review.py', 'prospective_extraction.py')]
    protocol = dict(schema_version=1, frozen_at=datetime.now().astimezone().isoformat(),
        candidate_sha256={str(p.resolve()): digest(p) for p in candidate_paths},
        source_sha256={str(p.resolve()): digest(p) for p in paths},
        known_raw=sorted(known), similarity_threshold=0.85,
        policy='Future observation only; all novel raw strings, no selection by model confidence. '
               'No predictions or saved outputs supplied as ground truth; human review still required.')
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'protocol.json', protocol)
    print(f'Frozen {len(paths)} source files, {len(known)} known strings: {output}')


def select(raws, known):
    exact = {normalized_raw(raw) for raw in known}
    counts = dict(known=0, near_known=0, novel=0)
    novel = []
    # Normalized duplicates count once, preserving a deterministic original surface.
    seen = set()
    for raw in sorted(raws):
        key = normalized_raw(raw)
        if key in seen:
            continue
        seen.add(key)
        if key in exact:
            counts['known'] += 1
        elif close_to(raw, known):
            counts['near_known'] += 1
        else:
            counts['novel'] += 1
            novel.append(raw)
    return counts, novel


def is_future(source, protocol):
    stamp = re.fullmatch(r'schedule_from_google_(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})\.csv', source.name)
    if not stamp:
        raise ValueError('Expected timestamped schedule filename')
    frozen = datetime.fromisoformat(protocol['frozen_at'])
    observed = datetime.fromisoformat(f'{stamp[1]}T{stamp[2]}:{stamp[3]}').replace(tzinfo=frozen.tzinfo)
    return observed > frozen


def audit(protocol_path, source, output):
    protocol = read_json(protocol_path)
    if protocol.get('schema_version') != 1:
        raise ValueError('Unsupported protocol')
    for name, expected in protocol['candidate_sha256'].items():
        if digest(Path(name)) != expected:
            raise ValueError(f'Frozen candidate changed: {name}')
    source_hash = digest(source)
    future = is_future(source, protocol)
    # Old files do not become independent merely because they contain unseen text.
    if future:
        counts, novel = select(raw_cells(source), protocol['known_raw'])
    else:
        counts, novel = {}, []
    if digest(source) != source_hash:
        raise ValueError('Source changed during audit')
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'audit.json', dict(source=str(source.resolve()), source_sha256=source_hash,
        protocol_sha256=digest(protocol_path), prospective=future, counts=counts,
        status=('awaiting_independent_labels' if novel else 'no_eligible_cases') if future else 'predates_freeze',
        accuracy=None, automatic_application=False,
        limitations=['Filename timestamp assumes local observation time; copying or renaming old data is not a new observation.',
                     'Novel-string cohort does not measure overall schedule accuracy.',
                     'Human labels and frozen predictions must be collected before evaluation.']))
    save_json(output / 'unlabelled.json', [dict(id=hashlib.sha256(raw.encode()).hexdigest()[:20], raw_cell=raw)
                                         for raw in novel])
    print(f'Prospective: {future}; eligible strings: {len(novel)}; {output}')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest='command', required=True)
    freezing = commands.add_parser('freeze')
    for flag in ('data', 'model', 'output'):
        freezing.add_argument('--' + flag, type=Path, required=True)
    auditing = commands.add_parser('audit')
    for flag in ('protocol', 'source', 'output'):
        auditing.add_argument('--' + flag, type=Path, required=True)
    args = cli.parse_args()
    if args.command == 'freeze':
        freeze(args.data, args.model, args.output)
    else:
        audit(args.protocol, args.source, args.output)
