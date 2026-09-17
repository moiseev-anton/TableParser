"""Version extraction artifacts and select verified shadow candidates; never production."""

import argparse
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from extraction_review import read_json, save_json
from prospective_extraction import digest
from prospective_review import score


def stamp():
    return datetime.now(timezone.utc).isoformat()


def version_path(root, version):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', version):
        raise ValueError('Version must contain letters, numbers, underscores or hyphens')
    return root / 'versions' / version


def register(root, version, source):
    target = version_path(root, version)
    names = ('model.joblib', 'training_manifest.json', 'summary.json', 'predictions.json')
    hashes = {name: digest(source / name) for name in names}
    target.mkdir(parents=True, exist_ok=False)
    for name in names:
        shutil.copyfile(source / name, target / name)
        if digest(target / name) != hashes[name]:
            raise ValueError('Source changed during registration')
    save_json(target / 'registration.json', dict(version=version, registered_at=stamp(),
        source=str(source.resolve()), files_sha256=hashes, scope='shadow_extraction_only'))
    return dict(version=version, directory=str(target), status='registered_not_selected')


def verify(root, version):
    target = version_path(root, version)
    record = read_json(target / 'registration.json')
    if record['version'] != version:
        raise ValueError('Registration version changed')
    for name in ('model.joblib', 'training_manifest.json', 'summary.json', 'predictions.json'):
        if digest(target / name) != record['files_sha256'].get(name):
            raise ValueError(f'Registered artifact changed: {name}')
    return target


def assess(root, version, policy_path=None, pack=None):
    target = verify(root, version)
    blocks = []
    result = dict(version=version, scope='shadow_extraction_only', production_activation=False)
    if policy_path is None:
        blocks.append('acceptance_policy_missing')
    if pack is None:
        blocks.append('independent_review_missing')
    if blocks:
        return dict(result, eligible=False, blockers=blocks)
    policy = read_json(policy_path)
    minimum, accuracy, exclusions = (policy.get(k) for k in
        ('minimum_reviewed_cells', 'minimum_exact_cell_accuracy', 'maximum_excluded_fraction'))
    if (type(minimum) is not int or minimum < 1 or
        any(type(v) not in (int, float) or not 0 <= v <= 1 for v in (accuracy, exclusions))):
        raise ValueError('Invalid explicit acceptance policy')
    # Recalculate from labels and protected predictions, never trust an editable result.json.
    with tempfile.TemporaryDirectory() as tmp:
        scored = Path(tmp) / 'score'
        score(pack, scored)
        metrics = read_json(scored / 'result.json')
    protocol = read_json(pack / 'protocol_snapshot.json')
    model_hashes = [h for p, h in protocol['candidate_sha256'].items() if Path(p).name == 'model.joblib']
    if model_hashes != [digest(target / 'model.joblib')]:
        blocks.append('review_is_for_another_model')
    audit = read_json(pack / 'audit.json')
    if audit.get('prospective') is not True:
        blocks.append('review_is_not_prospective')
    if metrics['reviewed'] < minimum:
        blocks.append('insufficient_reviewed_cells')
    if metrics['exact_cell_accuracy'] is None or metrics['exact_cell_accuracy'] < accuracy:
        blocks.append('exact_accuracy_below_policy')
    if not metrics['total'] or len(metrics['excluded']) / metrics['total'] > exclusions:
        blocks.append('excluded_fraction_above_policy')
    return dict(result, eligible=not blocks, blockers=blocks, policy=policy,
        policy_sha256=digest(policy_path), pack_manifest_sha256=digest(pack / 'manifest.json'),
        review_sha256=metrics['review_sha256'], reviewed=metrics['reviewed'],
        exact_cell_accuracy=metrics['exact_cell_accuracy'])


def transition(root, version=None, policy_path=None, pack=None, rollback=False):
    root.mkdir(parents=True, exist_ok=True)
    lock = root / 'selection.lock'
    # Exclusive lock avoids concurrent lost updates; state and history change atomically.
    handle = lock.open('x')
    try:
        path = root / 'selection.json'
        state = read_json(path) if path.exists() else dict(active=None, history=[])
        if rollback:
            if not state['history']:
                raise ValueError('No selection history to roll back')
            version = state['history'][-1]['previous']
            if version is not None:
                verify(root, version)
            evidence = dict(action='rollback')
        else:
            evidence = assess(root, version, policy_path, pack)
            if not evidence['eligible']:
                raise ValueError('Candidate blocked: ' + ', '.join(evidence['blockers']))
        if version == state['active']:
            return state
        event = dict(at=stamp(), previous=state['active'], selected=version, evidence=evidence)
        state = dict(active=version, history=state['history'] + [event], scope='shadow_extraction_only')
        temporary = root / 'selection.tmp'
        save_json(temporary, state)
        os.replace(temporary, path)
        return state
    finally:
        handle.close()
        lock.unlink()


def change(root, **kwargs):
    return transition(root, **kwargs)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registry', type=Path, default=Path('data/extraction_registry'))
    sub = cli.add_subparsers(dest='command', required=True)
    reg = sub.add_parser('register')
    reg.add_argument('--version', required=True)
    reg.add_argument('--source', type=Path, required=True)
    for name in ('check', 'select'):
        command = sub.add_parser(name)
        command.add_argument('--version', required=True)
        command.add_argument('--policy', type=Path)
        command.add_argument('--pack', type=Path)
    sub.add_parser('rollback')
    args = cli.parse_args()
    if args.command == 'register':
        result = register(args.registry, args.version, args.source)
    elif args.command == 'check':
        result = assess(args.registry, args.version, args.policy, args.pack)
    else:
        result = change(args.registry, rollback=args.command == 'rollback',
            **(dict(version=args.version, policy_path=args.policy, pack=args.pack) if args.command == 'select' else {}))
    print(json.dumps(result, ensure_ascii=False, indent=2))
