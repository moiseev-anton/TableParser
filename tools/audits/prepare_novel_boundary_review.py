"""Prepare a retrospective blind boundary audit, excluding recorded exposure."""

import csv
import hashlib
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from extraction_review import read_json, save_json
from prospective_extraction import digest, select
from prospective_review import finish_pack
from structural_review import close_to
from config.settings import settings


def collect_raw(value):
    if isinstance(value, dict):
        if isinstance(value.get('raw_cell'), str):
            yield value['raw_cell']
        for raw in value.get('known_raw', []):
            if isinstance(raw, str):
                yield raw
        for child in value.values():
            yield from collect_raw(child)
    elif isinstance(value, list):
        for child in value:
            yield from collect_raw(child)


def representatives(raws):
    """One deterministic representative per connected near-duplicate component."""
    remaining = set(raws)
    result = []
    while remaining:
        seed = min(remaining)
        remaining.remove(seed)
        component, pending = [seed], [seed]
        while pending:
            current = pending.pop()
            neighbours = {raw for raw in remaining if close_to(raw, [current])}
            remaining -= neighbours
            component.extend(neighbours)
            pending.extend(neighbours)
        result.append(sorted(component))
    return sorted(result)


def prepare(output):
    sources = sorted((ROOT / 'data').glob('schedule_from_google_*.csv'))[-3:]
    if not sources:
        raise ValueError('No schedule files')
    refs = set()
    for pattern in ('training_manifest.json', 'predictions.json', 'unlabelled.json', 'protocol.json'):
        refs.update((ROOT / 'data/extraction_ml').rglob(pattern))
    refs.update((ROOT / 'data/extraction').rglob('*.json'))
    refs.update((ROOT / 'tests/fixtures').glob('*lesson*.json'))
    reference_hashes = {str(p.relative_to(ROOT)): digest(p) for p in sorted(refs)}
    known = set()
    for path in sorted(refs):
        known.update(collect_raw(read_json(path)))
    # Even revoked decisions count as prior exposure, not as correct labels.
    with closing(sqlite3.connect(settings.KNOWLEDGE_DB.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        corrections = db.execute('SELECT id, raw_cell FROM confirmed_corrections ORDER BY id').fetchall()
    known.update(raw for _, raw in corrections)
    rows = []
    source_hashes = {str(p.relative_to(ROOT)): digest(p) for p in sources}
    for path in sources:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            rows.extend(csv.DictReader(stream))
    counts, novel = select({r['raw_cell'] for r in rows if r.get('raw_cell')}, known)
    components = representatives(novel)
    selected = [component[0] for component in components]
    cases = [dict(id=hashlib.sha256(raw.encode()).hexdigest()[:20], raw_cell=raw) for raw in selected]
    config_path = ROOT / 'config/extraction_proposals.json'
    config = read_json(config_path)
    model = ROOT / config['model']
    if digest(model) != config['model_sha256']:
        raise ValueError('Active model hash mismatch')
    for name, expected in config['decoder_sha256'].items():
        if digest(ROOT / name) != expected:
            raise ValueError(f'Active decoder hash mismatch: {name}')
    paths = [model, config_path] + [ROOT / name for name in config['decoder_sha256']]
    protocol = dict(schema_version=1, frozen_at=datetime.now(timezone.utc).isoformat(),
                    candidate_sha256={str(p.resolve()): digest(p) for p in paths})
    for path in sources:
        if digest(path) != source_hashes[str(path.relative_to(ROOT))]:
            raise ValueError('Source changed')
    for path in refs:
        if digest(path) != reference_hashes[str(path.relative_to(ROOT))]:
            raise ValueError('Reference changed')
    output.mkdir(parents=True, exist_ok=False)
    limitations = ['Retrospective diagnostic selection, not a prospective holdout or activation gate.',
                   'Known and near-known recorded exposure excluded at similarity 0.85; this does not prove statistical independence.',
                   'Unique raw strings, not schedule-row accuracy; no lesson association or entity resolution evaluation.',
                   'Do not inspect frozen predictions before human annotation.']
    save_json(output / 'audit.json', dict(evaluation='retrospective_novel_boundaries', prospective=False,
        automatic_application=False, counts=counts, selected=len(cases), source_sha256=source_hashes,
        reference_sha256=reference_hashes, correction_exposure=corrections,
        similarity_threshold=0.85, components=components,
        selection='Lexicographic representative of each connected similarity component, before inference',
        selected_statuses={raw: sorted({r.get('review_status', '') for r in rows if r.get('raw_cell') == raw}) for raw in selected},
        limitations=limitations))
    save_json(output / 'unlabelled.json', cases)
    finish_pack(protocol, cases, output, model)
    manifest = read_json(output / 'manifest.json')
    manifest['scope'] = 'Retrospective blind extraction-boundary audit of strings outside recorded exposure.'
    manifest['limitations'] = limitations
    save_json(output / 'manifest.json', manifest)
    readme = output / 'README.md'
    readme.write_text('Ретроспективная диагностика текущей модели markers_v4_02. '
        'Это не строгий проспективный тест. Проверяем только границы фрагментов исходной строки.\n\n'
        + readme.read_text(encoding='utf-8'), encoding='utf-8')
    print(dict(counts=counts, selected=len(cases), statuses=read_json(output / 'audit.json')['selected_statuses']))


if __name__ == '__main__':
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output', type=Path, required=True)
    prepare(cli.parse_args().output)
