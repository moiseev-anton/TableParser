"""Review changed familiar raw strings separately from strict novel-string evaluation."""

import argparse
import hashlib
from pathlib import Path

from extraction_ml import normalized_raw
from extraction_review import read_json, save_json
from prospective_extraction import digest, raw_cells, is_future
from prospective_review import finish_pack
from structural_review import close_to


def classify(raws, known):
    exact = set(known)
    normalized = {normalized_raw(raw) for raw in known}
    result = {key: [] for key in ('known_exact', 'format_changed', 'near_known', 'novel')}
    for raw in sorted(set(raws)):
        if raw in exact:
            category = 'known_exact'
        elif normalized_raw(raw) in normalized:
            category = 'format_changed'
        elif close_to(raw, known):
            category = 'near_known'
        else:
            category = 'novel'
        result[category].append(raw)
    return result


def prepare_changes(protocol_path, source, output, limit=20):
    if type(limit) is not int or limit < 1:
        raise ValueError('limit must be positive')
    protocol = read_json(protocol_path)
    for name, expected in protocol['candidate_sha256'].items():
        if digest(Path(name)) != expected:
            raise ValueError(f'Frozen candidate changed: {name}')
    if not is_future(source, protocol):
        raise ValueError('Source predates the frozen candidate')
    source_hash = digest(source)
    cohorts = classify(raw_cells(source), protocol['known_raw'])
    eligible = [(raw, cohort) for cohort in ('format_changed', 'near_known') for raw in cohorts[cohort]]
    # Selection is fixed before predictions, not based on confidence or correctness.
    eligible.sort(key=lambda pair: hashlib.sha256(pair[0].encode()).hexdigest())
    cases = [dict(id=hashlib.sha256(raw.encode()).hexdigest()[:20], raw_cell=raw)
             for raw, cohort in eligible[:limit]]
    models = [Path(p) for p in protocol['candidate_sha256'] if Path(p).name == 'model.joblib']
    if len(models) != 1:
        raise ValueError('Expected one frozen model')
    if digest(source) != source_hash:
        raise ValueError('Source changed during preparation')
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'audit.json', dict(source=str(source.resolve()), source_sha256=source_hash,
        protocol_sha256=digest(protocol_path), prospective=False, observed_after_freeze=True,
        evaluation='familiar_changes_diagnostic', accuracy=None, automatic_application=False,
        counts={key: len(rows) for key, rows in cohorts.items()}, selected=len(cases),
        limit=limit, unselected_changes=max(0, len(eligible)-limit),
        selection='sha256(raw), before inference',
        limitations=['Familiar/near-training strings; not independent generalization accuracy.',
                     'A changed string is not necessarily a typo or parser error.',
                     'All daily packs can overlap; do not sum them as independent observations.']))
    save_json(output / 'unlabelled.json', cases)
    save_json(output / 'cohorts.json', cohorts)
    finish_pack(protocol, cases, output, models[0])
    # Preserve diagnostic status in the UI/scoring contract, not only in an extra report.
    manifest_path = output / 'manifest.json'
    manifest = read_json(manifest_path)
    manifest['scope'] = 'Diagnostic extraction of changed familiar strings, not independent novel-string accuracy.'
    manifest['limitations'] = ['Changed familiar strings intentionally overlap known/training patterns.',
                               'Daily packs may repeat strings; no automatic confirmation or independent accuracy claim.']
    save_json(manifest_path, manifest)
    original = (output / 'README.md').read_text(encoding='utf-8')
    (output / 'README.md').write_text('# Изменения знакомых строк — диагностика\n\n'
        'Этот пакет не входит в строгую независимую выборку и не допускает модель к активации.\n\n'
        + original, encoding='utf-8')
    print({key: len(rows) for key, rows in cohorts.items()})


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--protocol', type=Path, required=True)
    cli.add_argument('--source', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--limit', type=int, default=20)
    args = cli.parse_args()
    prepare_changes(args.protocol, args.source, args.output, args.limit)
