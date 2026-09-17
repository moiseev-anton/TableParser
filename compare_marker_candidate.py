"""Compare marker candidates on identical controls with explicit label-policy changes."""

import argparse
from pathlib import Path

from extraction_marker_training import POLICY, repair
from extraction_review import read_json, save_json
from extraction_value_metrics import value_metrics
from prospective_extraction import digest


def compare(before_dir, after_dir, output):
    result, detail, migrations = {}, {}, []
    paths = []
    for cohort, filename in [('structural', 'structural_cases.json'), ('known', 'known_cases.json')]:
        paths.extend([before_dir/filename, after_dir/filename])
        before, after = (read_json(p) for p in paths[-2:])
        if [(r['id'], r['raw_cell']) for r in before] != [(r['id'], r['raw_cell']) for r in after]:
            raise ValueError('Comparison cohorts differ')
        rows = []
        for old, new in zip(before, after):
            def keys(spans):
                return {(s['field'], s['start'], s['end']) for s in spans}
            if keys(old['expected_spans']) != keys(new['expected_spans']):
                raise ValueError('Original expected labels differ')
            expected = old['expected_spans']
            if cohort == 'known':
                expected = repair(dict(raw_cell=old['raw_cell'], spans=expected))['spans']
                if keys(expected) != keys(old['expected_spans']):
                    migrations.append(dict(id=old['id'], raw_cell=old['raw_cell'],
                        before_spans=old['expected_spans'], after_spans=expected, policy=POLICY))
            a = dict(old, expected_spans=expected)
            b = dict(new, expected_spans=expected)
            correct_a = bool(value_metrics([a])['exact_cells'])
            correct_b = bool(value_metrics([b])['exact_cells'])
            status = ('both_correct' if correct_a else 'fixed') if correct_b else ('regressed' if correct_a else 'both_wrong')
            rows.append(dict(id=old['id'], raw_cell=old['raw_cell'], expected_spans=expected,
                before_spans=old['predicted_spans'], predicted_spans=new['predicted_spans'], status=status))
        result[cohort] = dict(cells=len(rows),
            before=value_metrics([dict(r, predicted_spans=r['before_spans']) for r in rows]),
            after=value_metrics(rows),
            states={s: sum(r['status']==s for r in rows) for s in ('both_correct','fixed','regressed','both_wrong')})
        detail[cohort] = rows
    output.mkdir(parents=True, exist_ok=False)
    save_json(output/'summary.json', dict(cohorts=result, label_policy=POLICY,
        migrated_labels=len(migrations), automatic_application=False,
        input_sha256={str(p.resolve()):digest(p) for p in paths + [Path(__file__),
            Path(__file__).with_name('extraction_marker_training.py'),
            Path(__file__).with_name('extraction_value_metrics.py')]},
        limitations=['Known development cases with weak structural alignment; not independent accuracy.',
                     'Explicit migrated expectations are used for BOTH models; originals remain in source reports.']))
    save_json(output/'label_migrations.json', migrations)
    save_json(output/'cases.json', detail)
    print({k:v['states'] for k,v in result.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('before', 'after', 'output'):
        parser.add_argument('--'+flag, type=Path, required=True)
    args = parser.parse_args()
    compare(args.before, args.after, args.output)
