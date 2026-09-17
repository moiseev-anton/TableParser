"""Reconcile linked extraction with teacher identity proposals without applying them."""

import copy
import re


def reconcile(graph, advisor, *, context=None, seen=None):
    fragments = {f['id']: f for f in graph['fragments']}
    result = []
    for node in graph['lessons']:
        bindings = {b['target']: b for b in node['bindings']}
        item = {'lesson': node['id'], 'part': node['part'], 'subgroup': node['subgroup'],
                'automatic_application': False, 'extraction_reasons': [],
                'identity': {'status': 'not_attempted'}, 'other_field_differences': [], 'formatting_agreements': []}
        resolved = {}
        local_predictions = [p for p in graph.get('ml_proposals', []) if p['segment'] == node['segment']]
        for field in ('teacher', 'subject'):
            binding = bindings.get(field)
            fragment = fragments.get(binding['fragment']) if binding else None
            if fragment is None:
                # Absence of a teacher is valid in some lessons, but cannot be identified.
                reason = 'unresolved_' + field if binding else 'no_' + field
                item['extraction_reasons'].append(reason)
                continue
            resolved[field] = fragment['text']  # Never feed the corrected target name as the query.
            if not fragment.get('ml_exact_agreement', False):
                if field == 'teacher' and fragment.get('ml_name_format_agreement', False):
                    item['formatting_agreements'].append('teacher_terminal_punctuation')
                else:
                    item['extraction_reasons'].append(field + '_boundary_disagreement')
            if binding['origin'] == 'shared':
                # Continuations inherit a subject only when ML has no conflicting local subject.
                local = [p for p in local_predictions if p['field'] == field]
                if local:
                    item['extraction_reasons'].append(field + '_shared_local_conflict')
        if any(p['field'] == 'teacher' for p in local_predictions) and 'teacher' not in bindings:
            item['extraction_reasons'].append('unexpected_ml_teacher')
        item['extracted'] = resolved
        for binding in node['bindings']:
            if binding['field'] in ('teacher', 'subject'):
                continue
            fragment = fragments.get(binding['fragment'])
            if not fragment or not fragment.get('ml_exact_agreement', False):
                field = {'duration_hours': 'part', 'subgroup_marker': 'subgroup'}.get(binding['field'], binding['field'])
                containing = [p for p in graph.get('ml_proposals', []) if fragment and p['field'] == field
                              and p['start'] <= fragment['start'] and fragment['end'] <= p['end']]
                if fragment and binding['field'] in ('duration_hours','subgroup_marker') and any(
                    re.sub(r'[\s().]', '', p['text']).casefold() == re.sub(r'[\s().]', '', fragment['text']).casefold()
                    for p in containing):
                    item['formatting_agreements'].append(binding['target'] + '_punctuation')
                    continue
                item['other_field_differences'].append({'target': binding['target'],
                    'linked_text': fragment['text'] if fragment else None,
                    'reason': 'contained_in_larger_ml_span' if containing else 'boundary_disagreement',
                    'containing_ml_text': [p['text'] for p in containing]})
        item['ml_local_proposals'] = copy.deepcopy(local_predictions)
        if item['extraction_reasons']:
            item['status'] = 'extraction_review'
        elif not context or not seen or not all(context.get(k) for k in ('sheet_name', 'group', 'date', 'lesson_number')):
            item['status'] = 'context_required'
        else:
            request = {'context': dict(context), 'parser_output': [resolved]}
            identity = advisor.suggest(request, seen=seen)
            item['identity'] = identity
            item['status'] = 'identity_' + identity['status']
            if identity.get('suggested_teacher'):
                item['matches_supplied_teacher'] = identity['suggested_teacher'] == node['values'].get('teacher')
        result.append(item)
    return result
