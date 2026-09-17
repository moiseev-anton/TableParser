"""Offline links between lesson values, shared text fragments and ML proposals."""

import copy
import re

from extraction_dataset import occurrences
from parsers import split_lesson_parts
from teacher_names import full_name_occurrences, same_name_span


def segments(raw, lessons):
    chunks = split_lesson_parts(raw, [r['subject'] for r in lessons if r.get('subject')])
    result, offset = [], 0
    for chunk in chunks:
        if not chunk:
            continue  # Parser also skips empty pieces after trailing/repeated slashes.
        start = raw.find(chunk, offset)
        if start < 0:
            raise ValueError('Segment is not an original substring')
        result.append({'start': start, 'end': start + len(chunk), 'text': chunk})
        offset = start + len(chunk)
    return result


def build_graph(raw, lessons, swaps=None):
    """Values and part/subgroup relations are supplied, never inferred as gold spans.

    Shared references are allowed only for subjects/notes. Repeated teachers and
    rooms must have a unique occurrence in their own segment. Unsupported
    segmentation stays unresolved rather than assigning fields by proximity.
    """
    swaps = swaps or {}
    chunks = segments(raw, lessons)
    mapped = len(chunks) == len(lessons)
    graph = {'schema_version': 1, 'raw_cell': raw, 'boundary_status': 'unreviewed',
             'segments': chunks, 'fragments': [], 'lessons': [], 'issues': []}
    if not mapped:
        graph['issues'].append({'reason': 'segment_lesson_count_mismatch'})
    fragment_ids = {}

    def fragment(field, start, end):
        key = field, start, end
        if key not in fragment_ids:
            ident = 'f' + str(len(fragment_ids))
            fragment_ids[key] = ident
            graph['fragments'].append({'id': ident, 'field': field, 'start': start,
                                      'end': end, 'text': raw[start:end]})
        return fragment_ids[key]

    for index, lesson in enumerate(lessons):
        node = {'id': 'l' + str(index), 'part': int(lesson.get('part') or 0),
                'subgroup': int(lesson.get('subgroup') or 0), 'values': copy.deepcopy(lesson),
                'segment': index if mapped else None, 'bindings': []}
        graph['lessons'].append(node)
        values = [(f, lesson.get(f), f) for f in ('subject', 'teacher', 'classroom')]
        values += [('annotation', a['raw'], 'annotation:' + str(i))
                   for i, a in enumerate(lesson.get('annotations', []))]
        for field, value, target in values:
            if not value:
                continue
            surfaces = [k for k, v in swaps.get(field + 's', {}).items() if v == value]
            # Literal full spelling wins over a shorter configured alias such as РОВ.
            matches = occurrences(raw, value) or sorted({m for surface in surfaces for m in occurrences(raw, surface)})
            if field == 'teacher' and not matches:
                matches = full_name_occurrences(raw, value)
            local = [m for m in matches if mapped and chunks[index]['start'] <= m[0]
                     and m[1] <= chunks[index]['end']]
            chosen, origin = None, 'unresolved'
            if len(local) == 1:
                chosen, origin = local[0], 'local'
            elif not local and mapped and field in ('subject', 'annotation') and len(matches) == 1:
                chosen, origin = matches[0], 'shared'
            elif not local and mapped and field == 'annotation':
                # A continuation inherits the note of its own part and subject,
                # not the identical note attached to a different time part.
                refs = {b['fragment'] for other in graph['lessons'][:-1]
                        if other['part'] == node['part'] and other['values'].get('subject') == lesson.get('subject')
                        for b in other['bindings'] if b['field'] == field and b['value'] == value and b['fragment']}
                linked = [(f['start'], f['end']) for f in graph['fragments'] if f['id'] in refs
                          and (f['start'], f['end']) in matches]
                if len(linked) == 1:
                    chosen, origin = linked[0], 'shared'
            binding = {'target': target, 'field': field, 'value': value,
                       'fragment': fragment(field, *chosen) if chosen else None, 'origin': origin}
            node['bindings'].append(binding)
            if not chosen:
                graph['issues'].append({'lesson': node['id'], 'target': target,
                    'reason': 'ambiguous_or_unmapped' if matches else 'surface_not_found',
                    'candidates': [list(m) for m in matches]})
        # The number of the time part is a relation, never the literal digit in 1ч.
        for field, pattern in [('duration_hours', r'(?<!\w)(\d+)\s*ч\.?'),
                               ('subgroup_marker', r'(?<!\w)([12])\s*п\b')]:
            if not mapped:
                continue
            for match in re.finditer(pattern, chunks[index]['text'], re.I):
                start = chunks[index]['start'] + match.start()
                node['bindings'].append({'target': field, 'field': field, 'value': int(match[1]),
                    'fragment': fragment(field, start, chunks[index]['start'] + match.end()), 'origin': 'local'})
    graph['time_parts'] = [{'part': part, 'lessons': [n['id'] for n in graph['lessons'] if n['part'] == part]}
                           for part in dict.fromkeys(n['part'] for n in graph['lessons'])]
    validate_graph(graph)
    return graph


def validate_graph(graph):
    fragments = {f['id']: f for f in graph['fragments']}
    if len(fragments) != len(graph['fragments']):
        raise ValueError('Duplicate fragment ID')
    for f in fragments.values():
        if not 0 <= f['start'] < f['end'] <= len(graph['raw_cell']) or graph['raw_cell'][f['start']:f['end']] != f['text']:
            raise ValueError('Invalid raw offsets')
    slots = set()
    for node in graph['lessons']:
        slot = node['part'], node['subgroup']
        if slot in slots:
            raise ValueError('Duplicate lesson slot')
        slots.add(slot)
        for binding in node['bindings']:
            if binding['fragment'] is not None and binding['fragment'] not in fragments:
                raise ValueError('Unknown fragment')
    return graph


def attach_ml(graph, predict):
    """Run single-lesson ML on segments; preserve values and unresolved links.

    Each proposal carries absolute offsets. Agreement is a diagnostic against
    weak linked boundaries, not an accuracy score against confirmed boundaries.
    """
    result = copy.deepcopy(graph)
    predictions = []
    for index, segment in enumerate(graph['segments']):
        for span in predict(segment['text']):
            start, end = segment['start'] + span['start'], segment['start'] + span['end']
            if not segment['start'] <= start < end <= segment['end'] or graph['raw_cell'][start:end] != span['text']:
                raise ValueError('ML span outside its segment or text mismatch')
            predictions.append(dict(span, start=start, end=end, segment=index))
    result['ml_proposals'] = predictions
    for f in result['fragments']:
        field = {'duration_hours': 'part', 'subgroup_marker': 'subgroup'}.get(f['field'], f['field'])
        f['ml_exact_agreement'] = any(p['field'] == field and p['start'] == f['start']
                                       and p['end'] == f['end'] for p in predictions)
        if field == 'teacher':
            f['ml_name_format_agreement'] = any(p['field'] == field and same_name_span(graph['raw_cell'],f,p)
                                                for p in predictions)
    result['automatic_application'] = False
    return result
