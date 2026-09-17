"""Prepare blind extraction review and score frozen predictions, without training."""

import argparse
import importlib.metadata
from datetime import datetime, timezone
from pathlib import Path

from extraction_ml import FIELDS, bio_labels, span_metrics
from extraction_review import read_json, save_json
from extraction_value_metrics import POLICY, value_metrics
from prospective_extraction import audit, digest


def predictor(model_path):
    import joblib
    from extraction_v2 import predict_joint
    model = joblib.load(model_path)
    return lambda raw: predict_joint(raw, model['vectorizer'], model['heads'])


def prepare(protocol_path, source, output):
    protocol = read_json(protocol_path)
    models = [Path(p) for p in protocol['candidate_sha256'] if Path(p).name == 'model.joblib']
    if len(models) != 1:
        raise ValueError('Protocol must identify exactly one model')
    # The original audit and decoder are frozen; this orchestration is separate.
    audit(protocol_path, source, output)
    cases = read_json(output / 'unlabelled.json')
    finish_pack(protocol, cases, output, models[0])


def finish_pack(protocol, cases, output, model_path):
    """Shared storage/UI contract; cohort eligibility is determined by the caller."""
    predict = predictor(model_path) if cases else None
    predictions = [dict(row, predicted_spans=predict(row['raw_cell'])) for row in cases]
    for name, expected in protocol['candidate_sha256'].items():
        if digest(Path(name)) != expected:
            raise ValueError(f'Candidate changed during preparation: {name}')
    save_json(output / 'predictions.json', predictions)
    save_json(output / 'protocol_snapshot.json', protocol)
    review_dir = output / 'review'
    review_dir.mkdir()
    for row in cases:
        save_json(review_dir / (row['id'] + '.json'), dict(row, status='pending',
            decision=dict(spans=[], absent=[], complete=False, reviewer='', evidence='')))
    # A completed manifest distinguishes a prepared pack from an interrupted run.
    protected = ('audit.json', 'unlabelled.json', 'predictions.json', 'protocol_snapshot.json')
    save_json(output / 'manifest.json', dict(schema_version=1,
        prepared_at=datetime.now(timezone.utc).isoformat(),
        files_sha256={name: digest(output / name) for name in protected},
        workflow_sha256=digest(Path(__file__)),
        packages={name: importlib.metadata.version(name) for name in ('scikit-learn', 'numpy', 'joblib')},
        case_ids=[row['id'] for row in cases],
        scope='Exact raw text extraction boundaries only; no identity or lesson-structure accuracy.',
        limitations=['Known/near-known strings excluded. Unique-string cohort, not all schedule rows.',
                     'Do not view predictions before independent annotation. Exclusions must be explained.',
                     'Repeated packs of the same strings are not independent observations.']))
    (output / 'README.md').write_text(
        '# Проверка извлечения\n\n'
        f'Строк для проверки: {len(cases)}.\n\n'
        'Редактируйте только review/*.json. Предсказания сохранены отдельно; '
        'для независимой разметки не открывайте predictions.json до завершения.\n\n'
        'В decision.spans укажите field, start, end, text для каждого фрагмента raw_cell '
        '(start включительно, end не включительно, отсчёт с нуля). '
        'Не исправляйте опечатки: размечается исходный текст. '
        'Кабинет, примечание, маркеры часов и подгрупп выделяйте без внешних скобок. '
        'Внутренние скобки в названии предмета сохраняйте. '
        'В absent перечислите отсутствующие поля из subject, teacher, classroom, annotation, part, subgroup. '
        'Каждое поле должно быть представлено фрагментами либо перечислено в absent. '
        'Укажите reviewer, complete=true и status="reviewed".\n\n'
        'Если текст невозможно однозначно разметить, задайте status="excluded", '
        'decision.complete=true, reviewer и причину в evidence. '
        'Исключение видно в отчёте и не считается правильным ответом модели.\n\n'
        'Это отдельная проверка: knowledge.py review-confirm здесь не применяется. '
        'Команда расчёта: python prospective_review.py score --pack <эта_папка> --output <новая_папка>.\n',
        encoding='utf-8')
    print(f'Review prepared: {len(cases)} cases; {output}')


def validate_review(item, source):
    if item.get('id') != source['id'] or item.get('raw_cell') != source['raw_cell']:
        raise ValueError('Review source ID or raw text changed')
    status = item.get('status')
    decision = item.get('decision', {})
    if status not in ('reviewed', 'excluded') or decision.get('complete') is not True:
        raise ValueError('Review is incomplete')
    if not isinstance(decision.get('reviewer'), str) or not decision['reviewer'].strip():
        raise ValueError('Reviewer is required')
    if status == 'excluded':
        if not isinstance(decision.get('evidence'), str) or not decision['evidence'].strip():
            raise ValueError('Exclusion requires a reason')
        return None
    spans, absent = decision.get('spans'), decision.get('absent')
    if not isinstance(spans, list) or not isinstance(absent, list):
        raise ValueError('spans and absent must be lists')
    if any(not isinstance(f, str) or f not in FIELDS for f in absent) or len(absent) != len(set(absent)):
        raise ValueError('Invalid absent fields')
    seen, present = set(), set()
    raw = source['raw_cell']
    for span in spans:
        if not isinstance(span, dict):
            raise ValueError('Invalid span')
        field, start, end = span.get('field'), span.get('start'), span.get('end')
        if field not in FIELDS or type(start) is not int or type(end) is not int:
            raise ValueError('Invalid field or offsets')
        if not 0 <= start < end <= len(raw) or span.get('text') != raw[start:end]:
            raise ValueError('Span must match raw text and offsets')
        key = (field, start, end)
        if key in seen:
            raise ValueError('Duplicate span')
        seen.add(key)
        present.add(field)
    if present & set(absent) or present | set(absent) != set(FIELDS):
        raise ValueError('Every field must be marked present or absent, not both')
    # Validate token boundaries and same-field overlap; different fields can nest.
    bio_labels(raw, spans)
    return spans


def score(pack, output):
    manifest = read_json(pack / 'manifest.json')
    if manifest.get('schema_version') != 1:
        raise ValueError('Unsupported pack')
    for name in ('audit.json', 'unlabelled.json', 'predictions.json', 'protocol_snapshot.json'):
        if digest(pack / name) != manifest['files_sha256'].get(name):
            raise ValueError(f'Frozen pack changed: {name}')
    predictions = read_json(pack / 'predictions.json')
    cases = read_json(pack / 'unlabelled.json')
    protocol = read_json(pack / 'protocol_snapshot.json')
    metric_code = Path(__file__).resolve().with_name('extraction_ml.py')
    if digest(metric_code) != protocol['candidate_sha256'].get(str(metric_code)):
        raise ValueError('Frozen metric/validation code changed')
    ids = [row['id'] for row in cases]
    if len(ids) != len(set(ids)) or ids != manifest['case_ids'] or ids != [r['id'] for r in predictions]:
        raise ValueError('Pack case IDs differ')
    expected_paths = {item_id + '.json' for item_id in ids}
    if {p.name for p in (pack / 'review').glob('*.json')} != expected_paths:
        raise ValueError('Review files are missing or unexpected')
    rows, excluded, review_hashes = [], [], {}
    for source, prediction in zip(cases, predictions):
        path = pack / 'review' / (source['id'] + '.json')
        item = read_json(path)
        spans = validate_review(item, source)
        review_hashes[path.name] = digest(path)
        if prediction['raw_cell'] != source['raw_cell']:
            raise ValueError('Prediction source differs')
        if spans is None:
            excluded.append(dict(id=source['id'], reason=item['decision']['evidence']))
        else:
            rows.append(dict(prediction, expected_spans=spans))
    metrics = span_metrics(rows) if rows else None
    values = value_metrics(rows)
    output.mkdir(parents=True, exist_ok=False)
    save_json(output / 'result.json', dict(total=len(ids), reviewed=len(rows), excluded=excluded,
        metrics=metrics, exact_cell_accuracy=metrics['exact_cells']/len(rows) if rows else None,
        value_metrics=values,
        value_cell_accuracy=values['exact_cells']/len(rows) if rows else None,
        value_metric_policy=POLICY,
        value_metric_code_sha256=digest(Path(__file__).with_name('extraction_value_metrics.py')),
        status='scored' if rows else 'no_scored_cases',
        pack_manifest_sha256=digest(pack / 'manifest.json'), review_sha256=review_hashes,
        scoring_code_sha256=digest(Path(__file__)), automatic_application=False,
        scope=manifest['scope'], limitations=manifest['limitations']))
    save_json(output / 'cases.json', rows)
    print(f'Scored {len(rows)}/{len(ids)}; excluded {len(excluded)}; {output}')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest='command', required=True)
    preparing = commands.add_parser('prepare')
    for flag in ('protocol', 'source', 'output'):
        preparing.add_argument('--' + flag, type=Path, required=True)
    scoring = commands.add_parser('score')
    for flag in ('pack', 'output'):
        scoring.add_argument('--' + flag, type=Path, required=True)
    args = cli.parse_args()
    if args.command == 'prepare':
        prepare(args.protocol, args.source, args.output)
    else:
        score(args.pack, args.output)
