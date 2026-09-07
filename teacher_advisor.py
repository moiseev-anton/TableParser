"""Read-only teacher proposals from a pinned JSON model; no sklearn at runtime."""

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from teacher_ml import FEATURES, History, candidates, canonical_subject, identity, top_proposal


class TeacherAdvisor:
    def __init__(self, directory, catalog):
        self.directory = Path(directory)
        model_bytes = (self.directory / 'model.json').read_bytes()
        model = json.loads(model_bytes)
        if model['features'] != FEATURES or model['classes'] != [0, 1]:
            raise ValueError('Unsupported teacher model schema')
        self.catalog = {int(key): value for key, value in model['catalog'].items()}
        if self.catalog != catalog:
            raise ValueError('Teacher catalog changed; retrain and select a new model')
        self.weights, self.intercept = model['coefficients'], model['intercept']
        if len(self.weights) != len(FEATURES) or not all(math.isfinite(v) for v in self.weights + [self.intercept]):
            raise ValueError('Invalid teacher model coefficients')
        self.swaps = json.loads((self.directory / 'swaps.json').read_text(encoding='utf-8'))
        self.events = []
        for name in ('training_events.json', 'test_events.json'):
            self.events.extend(json.loads((self.directory / name).read_text(encoding='utf-8')))
        self.model_id = hashlib.sha256(model_bytes).hexdigest()

    def suggest(self, item, *, seen=None):
        base = {'model_sha256': self.model_id, 'model_directory': str(self.directory),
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
        for event in self.events:
            if event['ready'] < seen and identity(event) != identity(request):
                history.add(event)
                eligible += 1
        ids = candidates(request['query'], self.catalog)
        if not ids:
            return dict(base, status='unavailable', reason='empty_catalog')
        features = [history.features(request, key, self.catalog) for key in ids]
        logits = [self.intercept + sum(w * v for w, v in zip(self.weights, values)) for values in features]
        scores = [1 / (1 + math.exp(-z)) if z >= 0 else math.exp(z) / (1 + math.exp(z)) for z in logits]
        order, proposal, margin = top_proposal(ids, scores)
        return dict(base, status='ambiguous' if proposal is None else 'proposal',
                    query=request['query'], subject=request['subject'], history_as_of=seen,
                    history_events=eligible, score_margin=margin,
                    suggested_teacher=self.catalog[proposal] if proposal is not None else None,
                    candidates=[{'id': ids[i], 'teacher': self.catalog[ids[i]], 'rank_score': scores[i],
                                 'features': dict(zip(FEATURES, features[i]))} for i in order])


def attach_teacher_suggestions(items, ctx):
    relevant = [item for item in items if {'unknown_teacher', 'missing_teacher'} & set(item['reasons'])]
    if not relevant:
        return
    from config.settings import settings
    try:
        pointer = json.loads(settings.TEACHER_MODEL_POINTER.read_text(encoding='utf-8'))
        snapshot = ctx.store.load_catalog((settings.API_BASE_URL or '').rstrip('/'), 'teachers')
        if not snapshot:
            raise ValueError('Local teacher catalog unavailable')
        catalog = {int(row['id']): row['short_name'] for row in snapshot['items']}
        advisor = TeacherAdvisor(settings.DATA_DIR / 'ml' / pointer['directory'], catalog)
        for item in relevant:
            item['teacher_suggestion'] = advisor.suggest(item)
    except (OSError, ValueError, KeyError, TypeError) as error:
        # Model failure must not prevent the ordinary review workflow.
        for item in relevant:
            item['teacher_suggestion'] = {'status': 'unavailable', 'reason': str(error),
                                          'automatic_application': False}
