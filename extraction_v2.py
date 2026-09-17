"""Augmented training and joint decoding for single-lesson extraction experiments."""

import copy
import math
import re
from difflib import SequenceMatcher
from functools import lru_cache

from extraction_ml import (FIELDS, NEAR_DUPLICATE_RATIO, bio_labels, decode, features,
                           normalized_raw, normalized_spans, tokens)
from lesson_annotations import PATTERN as ANNOTATION_PATTERN


def remap(row, order, text=None):
    """Transform raw characters and all spans together; never infer labels from predictions."""
    raw = row['raw_cell']
    new = ''.join(raw[i] for i in order) if text is None else text
    left = len(new) - len(new.lstrip())
    right = len(new.rstrip())
    order, new = order[left:right], new[left:right]
    positions = {old: i for i, old in enumerate(order)}
    spans = []
    for span in row['spans']:
        surviving = sorted(positions[i] for i in range(span['start'], span['end']) if i in positions)
        if not surviving:
            continue
        if surviving != list(range(surviving[0], surviving[-1] + 1)):
            raise ValueError('Transformation split one span into disjoint fragments')
        spans.append(dict(field=span['field'], start=surviving[0], end=surviving[-1]+1,
                          text=new[surviving[0]:surviving[-1]+1]))
    return dict(row, raw_cell=new, spans=spans)


def remove_fields(row, fields):
    removed = set()
    raw = row['raw_cell']
    for span in row['spans']:
        if span['field'] in fields:
            start, end = span['start'], span['end']
            if start and end < len(raw) and raw[start-1] == '(' and raw[end] == ')':
                start, end = start-1, end+1
            removed.update(range(start, end))
    return remap(row, [i for i in range(len(raw)) if i not in removed])


def augment(row):
    """Known transformations of weak training spans; these are synthetic, not real labels."""
    row = dict(row, spans=normalized_spans(row['raw_cell'], row['spans']))
    raw, variants = row['raw_cell'], []
    fields = {s['field'] for s in row['spans']}
    if 'teacher' in fields:
        variants.append(('without_teacher', remove_fields(row, {'teacher'})))
        variants.append(('subject_only', remove_fields(row, set(FIELDS) - {'subject'})))
        text = list(raw)
        for span in row['spans']:
            if span['field'] == 'teacher':
                for i in range(span['start'], span['end']):
                    if text[i].isalpha():
                        text[i] = text[i].lower()
                        break
        variants.append(('lowercase_teacher', remap(row, list(range(len(raw))), ''.join(text))))
    if 'classroom' in fields:
        variants.append(('without_classroom', remove_fields(row, {'classroom'})))
    if '(' in raw or ')' in raw:
        # One deterministic bracket-loss variant per source avoids swamping genuine rows.
        opening = sum(ord(c) for c in row['id']) % 2 == 0
        removed_char = '(' if opening else ')'
        variants.append(('missing_open' if opening else 'missing_close',
                         remap(row, [i for i, c in enumerate(raw) if c != removed_char])))
    notes = [s for s in row['spans'] if s['field'] == 'annotation']
    if len(notes) == 1 and 'part' not in fields:
        note = notes[0]
        # Move the annotation as a whole; keep a real source space as its separator.
        if note['start'] and raw[note['start']-1].isspace() and note['end'] < len(raw):
            moved = set(range(note['start']-1, note['end']))
            order = [i for i in range(len(raw)) if i not in moved] + sorted(moved)
            variants.append(('annotation_at_end', remap(row, order)))
    result = []
    for kind, variant in variants:
        if variant['raw_cell'] == raw or not variant['raw_cell']:
            continue
        variant.update(id=row['id'] + ':' + kind, parent_id=row['id'], augmentation=kind)
        bio_labels(variant['raw_cell'], variant['spans'])
        result.append(variant)
    return result


def is_close(raw, others):
    text = normalized_raw(raw)
    return any(SequenceMatcher(None, text, normalized_raw(other), autojunk=False).ratio() >= NEAR_DUPLICATE_RATIO for other in others)


def marker_variants(row):
    base = remove_fields(dict(row, spans=normalized_spans(row['raw_cell'], row['spans'])), {'annotation', 'part', 'subgroup'})
    result = []
    for kind, marker, fields in [('hour', '(1ч)', ['part']),
                                 ('self_study_hour', '(Самостоятельная работа 1ч)', ['annotation', 'part']),
                                 ('subgroup', '(2п)', ['subgroup'])]:
        raw = base['raw_cell'] + ' ' + marker
        start = len(base['raw_cell']) + 1
        spans = base['spans'] + [dict(field=field, start=start, end=len(raw), text=marker) for field in fields]
        result.append(dict(base, id=row['id'] + ':marker_' + kind, parent_id=row['id'],
                           raw_cell=raw, spans=spans, augmentation='marker_' + kind))
    return result


def joint_states():
    states = [('O',) * len(FIELDS)]
    for field in FIELDS:
        for label in ('B', 'I'):
            row = ['O'] * len(FIELDS)
            row[FIELDS.index(field)] = label
            states.append(tuple(row))
    for note in ('B', 'I'):
        for part in ('B', 'I'):
            row = ['O'] * len(FIELDS)
            row[FIELDS.index('annotation')] = note
            row[FIELDS.index('part')] = part
            states.append(tuple(row))
    return states


STATES = joint_states()

MARKER_FIELDS = ('annotation', 'part', 'subgroup')


def marker_evidence(raw, parts):
    """Token positions that complete a meaningful note or explicit numeric marker.

    This validates surface syntax, not the identity or ordinal value of a part.
    A one-hour duration still needs the structural parser to assign its part.
    """
    evidence = [{i for i, token in enumerate(parts) if any(c.isalpha() for c in token['text'])}]
    for pattern in (r'(?<!\w)\d+\s*ч(?:ас(?:а|ов)?)?\.?(?!\w)',
                    r'(?<!\w)[12]\s*п\.?(?!\w)'):
        matches = list(re.finditer(pattern, raw, re.IGNORECASE))
        evidence.append({i for i, token in enumerate(parts)
                         if any(match.start() <= token['start'] and token['end'] <= match.end()
                                and any(c.isalpha() for c in token['text'])
                                and token['end'] >= match.end() - (1 if raw[match.end()-1] == '.' else 0)
                                for match in matches)})
    return evidence


def complete_marked_annotations(raw, spans):
    """Complete a known note only when the decoder already selected its region.

    The hour head may cover the whole note/hour expression while the note head
    loses its label. Reuse the parser's explicit note vocabulary, preserving
    offsets and refusing to overwrite any subject, teacher or classroom.
    """
    result = list(spans)
    for match in ANNOTATION_PATTERN.finditer(raw):
        start, end = match.span()
        overlap = [s for s in result if s['start'] < end and start < s['end']]
        if any(s['field'] not in ('annotation', 'part') for s in overlap):
            continue
        selected = any(s['field'] == 'annotation' and start <= s['start'] and s['end'] <= end
                       or s['field'] == 'part' and s['start'] <= match.start('label')
                       and s['end'] >= match.end('label') for s in overlap)
        if not selected:
            continue
        if any(s['field'] == 'annotation' and (s['start'] < start or s['end'] > end) for s in overlap):
            continue
        result = [s for s in result if not (s in overlap and s['field'] == 'annotation')]
        result.append(dict(field='annotation', start=start, end=end, text=raw[start:end]))
    return sorted(result, key=lambda s: (s['start'], s['end'], s['field']))


@lru_cache(maxsize=None)
def transition(previous, current, mask):
    """Legal BIO continuation and at most one span per field in a single lesson."""
    new_mask = mask
    for index, (before, after) in enumerate(zip(previous, current)):
        if after == 'I' and before == 'O':
            return None
        if after == 'B':
            # Multiple annotations are legitimate. Other fields have one contiguous span.
            if mask & (1 << index) and FIELDS[index] != 'annotation':
                return None
            new_mask |= 1 << index
    return new_mask


def joint_decode(raw, parts, probabilities):
    """Viterbi search, no beam pruning and no learned test-specific thresholds."""
    evidence = marker_evidence(raw, parts)
    layer = {(0, 0, 0): (0.0, None)}
    backpointers = []
    for position, token in enumerate(parts):
        emissions = []
        for state in STATES:
            # A name, subject or room cannot begin with punctuation alone.
            if any(state[FIELDS.index(f)] == 'B' for f in ('subject', 'teacher', 'classroom')) and not any(c.isalnum() for c in token['text']):
                emissions.append(float('-inf'))
            else:
                emissions.append(sum(math.log(max(1e-15, probabilities[field][position].get(label, 0.0)))
                                     for field, label in zip(FIELDS, state)))
        next_layer = {}
        for (mask, previous_index, pending), (score, _) in layer.items():
            for state_index, state in enumerate(STATES):
                if not math.isfinite(emissions[state_index]):
                    continue
                new_mask = transition(STATES[previous_index], state, mask)
                if new_mask is None:
                    continue
                new_pending = pending
                for bit, field in enumerate(MARKER_FIELDS):
                    label = state[FIELDS.index(field)]
                    if bit and label == 'B' and position in evidence[bit] and not any(c.isdigit() for c in token['text']):
                        break  # A separated unit needs its preceding number in the span.
                    if pending & (1 << bit) and label != 'I':
                        break  # Cannot end or restart a meaningless span.
                    if label == 'B':
                        new_pending |= 1 << bit
                    if label != 'O' and position in evidence[bit]:
                        new_pending &= ~(1 << bit)
                else:
                    key = new_mask, state_index, new_pending
                    candidate = score + emissions[state_index]
                    if key not in next_layer or candidate > next_layer[key][0]:
                        next_layer[key] = candidate, (mask, previous_index, pending)
                    continue
        backpointers.append({key: value[1] for key, value in next_layer.items()})
        layer = next_layer
    if not parts:
        return []
    key = max((k for k in layer if k[2] == 0), key=lambda k: layer[k][0])
    sequence = []
    for back in reversed(backpointers):
        sequence.append(STATES[key[1]])
        key = back[key]
    sequence.reverse()
    labels = {field: [row[index] for row in sequence] for index, field in enumerate(FIELDS)}
    return complete_marked_annotations(raw, decode(raw, parts, labels))


def predict_joint(raw, vectorizer, heads):
    parts = tokens(raw)
    if not parts:
        return []
    matrix = vectorizer.transform(features(raw, parts))
    probabilities = {}
    for field, head in heads.items():
        if isinstance(head, str):
            probabilities[field] = [{head: 1.0} for _ in parts]
        else:
            probabilities[field] = [dict(zip(head.classes_, values)) for values in head.predict_proba(matrix)]
    return joint_decode(raw, parts, probabilities)
