"""Masked samples for offline extraction experiments, not production activation."""
from collections import Counter

from extraction_ml import FIELDS, bio_labels, features, normalized_raw, tokens
from prepare_verified_pairs import close_text


def validate_partial(row):
    field = row['supervised_field']
    if field not in FIELDS or row.get('boundary_status') != 'human_verified':
        raise ValueError('Only verified fields are supported')
    parts = tokens(row['raw_cell'])
    if parts != row['tokens']:
        raise ValueError('Tokens changed since preparation')
    labels = row['partial_bio_labels']
    if len(labels) != len(parts) or any(label not in (None, 'B', 'I') for label in labels):
        raise ValueError('Invalid partial labels')
    span = row['verified_span']
    if span['field'] != field or row['raw_cell'][span['start']:span['end']] != span['text']:
        raise ValueError('Invalid verified span')
    positions = [i for i, p in enumerate(parts) if span['start'] <= p['start'] and p['end'] <= span['end']]
    if not positions or parts[positions[0]]['start'] != span['start'] or parts[positions[-1]]['end'] != span['end']:
        raise ValueError('Invalid token boundaries')
    expected = [None] * len(parts)
    for n, i in enumerate(positions):
        expected[i] = 'B' if n == 0 else 'I'
    if labels != expected:
        raise ValueError('Labels disagree with verified span')
    return parts


def build_samples(full_rows, partial_rows, fields=('subject', 'teacher', 'classroom')):
    """Each head has its own matrix; unknown tokens contribute no loss."""
    if not set(fields) <= set(FIELDS):
        raise ValueError('Unsupported head')
    groups, seen = {}, set()
    for row in partial_rows:
        validate_partial(row)
        if row['id'] in seen:
            raise ValueError('Duplicate partial row')
        seen.add(row['id'])
        if row['split'] not in ('training_candidate', 'development_only'):
            raise ValueError('Unsupported split')
        prior = groups.setdefault(row['group_id'], row['split'])
        if prior != row['split']:
            raise ValueError('Near-duplicate group crosses splits')
    # Do not reintroduce weak labels for the same raw string from the old set.
    partial_raw = {normalized_raw(row['raw_cell']) for row in partial_rows}
    heldout = [row['raw_cell'] for row in partial_rows if row['split'] == 'development_only']
    result = {field: dict(x=[], y=[], origins=[]) for field in fields}
    counts = Counter()
    for row in full_rows:
        if normalized_raw(row['raw_cell']) in partial_raw:
            counts['excluded_full_duplicate_of_partial'] += 1
            continue
        if any(close_text(row['raw_cell'], raw) for raw in heldout):
            counts['excluded_full_near_development'] += 1
            continue
        parts, labels = bio_labels(row['raw_cell'], row['spans'])
        x = features(row['raw_cell'], parts)
        for field in fields:
            result[field]['x'].extend(x)
            result[field]['y'].extend(labels[field])
            result[field]['origins'].extend([dict(id=row['id'],kind='full')] * len(x))
        counts['full_rows'] += 1
    for row in partial_rows:
        if row['split'] != 'training_candidate':
            counts['excluded_development_partial'] += 1
            continue
        field = row['supervised_field']
        if field not in result:
            continue
        x = features(row['raw_cell'], row['tokens'])
        for index, label in enumerate(row['partial_bio_labels']):
            if label is None:
                counts['masked_unknown_tokens'] += 1
                continue
            result[field]['x'].append(x[index])
            result[field]['y'].append(label)
            result[field]['origins'].append(dict(id=row['id'],kind='partial',token_index=index))
            counts['partial_tokens:'+field] += 1
        counts['partial_rows'] += 1
    return result, dict(counts)


def fit_heads(samples, vectorizer):
    """Use a frozen experiment vocabulary; caller owns model storage/evaluation."""
    from sklearn.linear_model import LogisticRegression
    heads = {}
    for field, sample in samples.items():
        if len(set(sample['y'])) < 2 or 'O' not in sample['y']:
            raise ValueError('Full-label background examples required for '+field)
        head = LogisticRegression(C=1., class_weight='balanced', max_iter=500, random_state=42)
        head.fit(vectorizer.transform(sample['x']), sample['y'])
        heads[field] = head
    return heads
