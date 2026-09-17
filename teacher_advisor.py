"""Read-only teacher proposals from a pinned JSON model; no sklearn at runtime."""

import hashlib
import copy
import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from teacher_ml import FEATURES, History, candidates, canonical_subject, identity, top_proposal
from teacher_names import full_name_key


class TeacherAdvisor:
    def __init__(self, directory, catalog, *, live_catalog=False, confirmation_records=None):
        self.directory = Path(directory)
        model_bytes = (self.directory / 'model.json').read_bytes()
        model = json.loads(model_bytes)
        if model['features'] != FEATURES or model['classes'] != [0, 1]:
            raise ValueError('Unsupported teacher model schema')
        frozen_catalog = {int(key): value for key, value in model['catalog'].items()}
        if not live_catalog and frozen_catalog != catalog:
            raise ValueError('Teacher catalog changed; retrain and select a new model')
        self.catalog = dict(catalog) if live_catalog else frozen_catalog
        self.history_ids = {key for key, name in frozen_catalog.items() if self.catalog.get(key) == name}
        self.catalog_changes = dict(added=sorted(self.catalog.keys() - frozen_catalog.keys()),
            removed=sorted(frozen_catalog.keys() - self.catalog.keys()),
            renamed=sorted(k for k in self.catalog.keys() & frozen_catalog.keys()
                           if self.catalog[k] != frozen_catalog[k]))
        self.catalog_sha256 = hashlib.sha256(json.dumps(self.catalog, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self.weights, self.intercept = model['coefficients'], model['intercept']
        if len(self.weights) != len(FEATURES) or not all(math.isfinite(v) for v in self.weights + [self.intercept]):
            raise ValueError('Invalid teacher model coefficients')
        self.swaps = json.loads((self.directory / 'swaps.json').read_text(encoding='utf-8'))
        self.events = []
        for name in ('training_events.json', 'test_events.json'):
            self.events.extend(json.loads((self.directory / name).read_text(encoding='utf-8')))
        self.model_id = hashlib.sha256(model_bytes).hexdigest()
        self.confirmation_records = confirmation_records
        self.history_snapshot_sha256 = (hashlib.sha256(json.dumps(confirmation_records,
            sort_keys=True, ensure_ascii=False).encode()).hexdigest() if confirmation_records is not None else '')

    def suggest(self, item, *, seen=None):
        base = {'model_sha256': self.model_id, 'model_directory': str(self.directory),
                'catalog_changes': self.catalog_changes,
                'catalog_sha256': self.catalog_sha256,
                'automatic_application': False, 'score_is_probability': False}
        rows = item['parser_output']
        if len(rows) != 1:
            return dict(base, status='unsupported', reason='multiple_segments')
        row = rows[0]
        # Identification only: a failed extraction must not be disguised as a name.
        if not row.get('teacher') or not row.get('subject'):
            return dict(base, status='unsupported', reason='missing_extracted_teacher_or_subject')
        seen = seen or datetime.now(timezone(timedelta(hours=3))).isoformat()[:16]
        request = dict(item['context'], query=row['teacher'], seen=seen,
                       subject=canonical_subject(row['subject'], self.swaps))
        history = History()
        eligible = 0
        events = self.events
        if self.confirmation_records is not None:
            from confirmed_teacher_history import merge
            events, details = merge(events, self.confirmation_records, self.catalog, self.swaps,
                                    seen=seen, query_context=item['context'])
            base['confirmed_history'] = details
            base['teacher_history_policy'] = 'confirmed_history_v1'
            base['teacher_history_sha256'] = self.history_snapshot_sha256
            base['teacher_history_confirmation_ids'] = sorted({i for d in details
                if d['status'] == 'added' for i in d['confirmation_ids']})
        for event in events:
            valid_id = (event['teacher_id'] in self.catalog if event.get('kind') == 'confirmed_live'
                        else event['teacher_id'] in self.history_ids)
            if valid_id and event['ready'] < seen and identity(event) != identity(request):
                history.add(event)
                eligible += 1
        ids = candidates(request['query'], self.catalog)
        key = full_name_key(request['query'])
        exact = [identity for identity, name in self.catalog.items()
                 if key is not None and full_name_key(name) == key]
        if len(exact) == 1 and exact[0] not in ids:
            ids.append(exact[0])
        if not ids:
            return dict(base, status='unavailable', reason='empty_catalog')
        features = [history.features(request, key, self.catalog) for key in ids]
        logits = [self.intercept + sum(w * v for w, v in zip(self.weights, values)) for values in features]
        scores = [1 / (1 + math.exp(-z)) if z >= 0 else math.exp(z) / (1 + math.exp(z)) for z in logits]
        order, proposal, margin = top_proposal(ids, scores)
        basis = 'model_ranking'
        if len(exact) == 1:
            proposal, margin, basis = exact[0], None, 'exact_catalog_name'
            # Retain model scores as diagnostics, but show the explicit name first.
            order = sorted(order, key=lambda i: ids[i] != proposal)
        elif len(exact) > 1:
            proposal, margin, basis = None, None, 'duplicate_exact_catalog_name'
        return dict(base, status='ambiguous' if proposal is None else 'proposal',
                    selection_basis=basis,
                    query=request['query'], subject=request['subject'], history_as_of=seen,
                    history_events=eligible, score_margin=margin,
                    suggested_teacher=self.catalog[proposal] if proposal is not None else None,
                    candidates=[{'id': ids[i], 'teacher': self.catalog[ids[i]], 'rank_score': scores[i],
                                 'features': dict(zip(FEATURES, features[i]))} for i in order])

def identification_input(item):
    """Use literal extraction for identification without rewriting parser provenance."""
    request = copy.deepcopy(item)
    extraction = item.get('extraction_proposal') or {}
    if extraction.get('status') == 'applied_for_review':
        request['parser_output'] = copy.deepcopy(extraction.get('lessons', []))
        request['reasons'] = ['unknown_teacher']
    return request


def attach_teacher_suggestions(items, ctx):
    relevant = [item for item in items if not item.get('prior_confirmation_proposal')
                and (item.get('extraction_proposal', {}).get('status') == 'applied_for_review'
                     or {'unknown_teacher', 'missing_teacher'} & set(item['reasons']))]
    if not relevant:
        return
    from config.settings import settings
    try:
        pointer = json.loads(settings.TEACHER_MODEL_POINTER.read_text(encoding='utf-8'))
        service = getattr(ctx, 'teacher_service', None)
        if service is None or not service.repo.items:
            raise ValueError('Local teacher catalog unavailable')
        catalog = {int(row.id): row.short_name for row in service.repo.items}
        from confirmed_teacher_history import read_records
        records = read_records(ctx.store.path)
        advisor = TeacherAdvisor(settings.DATA_DIR / 'ml' / pointer['directory'], catalog,
                                 live_catalog=True, confirmation_records=records)
        for item in relevant:
            item['teacher_suggestion'] = advisor.suggest(identification_input(item))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error) as error:
        print(f'Подбор преподавателей недоступен: {error}')
        # Model failure must not prevent the ordinary review workflow.
        for item in relevant:
            item['teacher_suggestion'] = {'status': 'unavailable', 'reason': str(error),
                                          'automatic_application': False}
