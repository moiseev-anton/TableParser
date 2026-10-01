"""Local, versioned catalog snapshots and provenance-preserving observations."""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class KnowledgeStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2, 3):
                raise ValueError(f"Unsupported knowledge database version: {version}")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS catalog_snapshots (
                    id INTEGER PRIMARY KEY, source TEXT NOT NULL,
                    resource TEXT NOT NULL, fetched_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS catalog_latest
                    ON catalog_snapshots(source, resource, id);
                CREATE TABLE IF NOT EXISTS sync_failures (
                    id INTEGER PRIMARY KEY, source TEXT NOT NULL,
                    resource TEXT NOT NULL, attempted_at TEXT NOT NULL,
                    error_type TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS archive_files (
                    id INTEGER PRIMARY KEY, path TEXT NOT NULL,
                    sha256 TEXT NOT NULL, imported_at TEXT NOT NULL,
                    UNIQUE(path, sha256)
                );
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY,
                    file_id INTEGER NOT NULL REFERENCES archive_files(id),
                    raw_cell TEXT NOT NULL, context TEXT NOT NULL,
                    output TEXT NOT NULL, archive_records TEXT NOT NULL,
                    record_numbers TEXT NOT NULL,
                    label_status TEXT NOT NULL DEFAULT 'unreviewed'
                        CHECK(label_status = 'unreviewed')
                );
                CREATE INDEX IF NOT EXISTS observation_raw ON observations(raw_cell);
                CREATE TABLE IF NOT EXISTS aliases (
                    kind TEXT NOT NULL, spelling TEXT NOT NULL,
                    target TEXT NOT NULL, source TEXT NOT NULL,
                    UNIQUE(kind, spelling, target, source)
                );
                CREATE TABLE IF NOT EXISTS confirmed_corrections (
                    id INTEGER PRIMARY KEY, raw_cell TEXT NOT NULL,
                    context TEXT NOT NULL, output TEXT NOT NULL,
                    reviewer TEXT NOT NULL, evidence TEXT NOT NULL,
                    confirmed_at TEXT NOT NULL,
                    UNIQUE(raw_cell, context, output, reviewer, evidence)
                );
                CREATE INDEX IF NOT EXISTS correction_raw
                    ON confirmed_corrections(raw_cell, context);
                CREATE TABLE IF NOT EXISTS correction_revocations (
                    correction_id INTEGER PRIMARY KEY REFERENCES confirmed_corrections(id),
                    reviewer TEXT NOT NULL, reason TEXT NOT NULL, revoked_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS catalog_exclusion_events (
                    id INTEGER PRIMARY KEY, source TEXT NOT NULL, resource TEXT NOT NULL,
                    entity_id INTEGER NOT NULL, excluded INTEGER NOT NULL CHECK(excluded IN (0,1)),
                    reviewer TEXT NOT NULL, reason TEXT NOT NULL, recorded_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS catalog_exclusion_lookup
                    ON catalog_exclusion_events(source, resource, entity_id, id);
                PRAGMA user_version = 3;
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def save_catalog(self, source, resource, items):
        if not items:
            raise ValueError("Empty catalog will not replace a saved snapshot")
        ids = [item["id"] for item in items]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate catalog IDs")
        with self.connect() as db:
            db.execute("INSERT INTO catalog_snapshots(source, resource, fetched_at, payload) VALUES(?,?,?,?)",
                       (source, resource, utc_now(), encode(items)))

    def load_catalog(self, source, resource):
        with self.connect() as db:
            row = db.execute("SELECT * FROM catalog_snapshots WHERE source=? AND resource=? ORDER BY id DESC LIMIT 1",
                             (source, resource)).fetchone()
        return dict(row, items=json.loads(row["payload"])) if row else None

    def record_sync_failure(self, source, resource, error):
        with self.connect() as db:
            db.execute("INSERT INTO sync_failures(source, resource, attempted_at, error_type) VALUES(?,?,?,?)",
                       (source, resource, utc_now(), type(error).__name__))

    def load_accumulated_catalog(self, source, resource):
        """Latest value per API ID across snapshots; absence is not deletion."""
        with self.connect() as db:
            rows = db.execute('SELECT * FROM catalog_snapshots WHERE source=? AND resource=? ORDER BY id',
                              (source, resource)).fetchall()
        if not rows:
            return None
        items, provenance = {}, {}
        for row in rows:
            for item in json.loads(row['payload']):
                key = item['id']
                if key not in provenance:
                    provenance[key] = dict(first_snapshot_id=row['id'], first_seen=row['fetched_at'])
                items[key] = item
                provenance[key].update(last_snapshot_id=row['id'], last_seen=row['fetched_at'])
        latest = rows[-1]
        present = {item['id'] for item in json.loads(latest['payload'])}
        for key, info in provenance.items():
            info['present_in_latest'] = key in present
        return dict(id=latest['id'], fetched_at=latest['fetched_at'], items=list(items.values()),
                    provenance=provenance)

    def catalog_exclusions(self, source, resource):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM catalog_exclusion_events WHERE source=? AND resource=? ORDER BY id',
                              (source.rstrip('/'), resource)).fetchall()
        latest = {row['entity_id']: dict(row) for row in rows}
        return {key: row for key, row in latest.items() if row['excluded']}

    def set_catalog_excluded(self, source, resource, entity_id, excluded, reviewer, reason):
        source = source.rstrip('/')
        if (not source or resource not in ('teachers', 'classrooms') or type(entity_id) is not int
                or type(excluded) is not bool or not isinstance(reviewer, str) or not reviewer.strip()
                or not isinstance(reason, str) or not reason.strip()):
            raise ValueError('Source, supported resource, integer ID, reviewer and reason required')
        snapshot = self.load_accumulated_catalog(source, resource)
        if not snapshot or not any(row['id'] == entity_id for row in snapshot['items']):
            raise ValueError('Entity ID was never observed in this source/resource')
        with self.connect() as db:
            db.execute('INSERT INTO catalog_exclusion_events '
                       '(source,resource,entity_id,excluded,reviewer,reason,recorded_at) VALUES(?,?,?,?,?,?,?)',
                       (source, resource, entity_id, int(excluded), reviewer.strip(), reason.strip(), utc_now()))

    def catalog_exclusion_history(self, source, resource):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                'SELECT * FROM catalog_exclusion_events WHERE source=? AND resource=? ORDER BY id',
                (source.rstrip('/'), resource))]

    def import_archive_file(self, path):
        import csv
        import io
        from collections import defaultdict
        from audit_archive import CONTEXT, FIELDS, records, signature

        path = Path(path).resolve()
        content = path.read_bytes()
        snapshot = Path(str(path) + '.review.json')
        snapshot_rows = defaultdict(list)
        if snapshot.exists():
            saved = json.loads(snapshot.read_text(encoding='utf-8'))
            if saved.get('schema_version') not in (1, 2):
                raise ValueError('Unknown schedule snapshot version')
            for saved_row in saved['rows']:
                snapshot_rows[tuple(saved_row.get(k, '') for k in (*CONTEXT, 'part', 'subgroup'))].append(saved_row)
        digest = hashlib.sha256(content).hexdigest()
        with self.connect() as db:
            if db.execute("SELECT id FROM archive_files WHERE path=? AND sha256=?", (str(path), digest)).fetchone():
                return 0
            reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""))
            missing = set(CONTEXT + FIELDS) - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"{path.name}: missing columns: {sorted(missing)}")
            grouped = defaultdict(list)
            for number, row in enumerate(reader, 1):
                if None in row or any(value is None for value in row.values()):
                    raise ValueError(f"{path.name}: malformed record {number}")
                grouped[tuple(row[k] for k in CONTEXT)].append((number, row))
            file_id = db.execute("INSERT INTO archive_files(path, sha256, imported_at) VALUES(?,?,?)",
                                 (str(path), digest, utc_now())).lastrowid
            for key, rows in grouped.items():
                output = []
                for _, row in rows:
                    lesson = records(signature([row]))[0]
                    if 'annotation' in row and 'annotations' not in row:
                        # Import edited scalar values while retaining unchanged rich notes.
                        from csv_review import lessons as csv_lessons
                        matches = snapshot_rows.get(tuple(row.get(k, '') for k in (*CONTEXT, 'part', 'subgroup')), [])
                        metadata = {k: matches[0].get(k, '') for k in ('annotations', 'diagnostics')} if len(matches) == 1 else {}
                        parsed = csv_lessons([{**metadata, **row}], validate_slots=False)[0]
                        lesson.update({k: parsed[k] for k in ('annotations', 'diagnostics')})
                    for field in ('annotations', 'diagnostics'):
                        if row.get(field):
                            value = json.loads(row[field])
                            if not isinstance(value, list):
                                raise ValueError(f"Invalid {field} in {path.name}")
                            lesson[field] = value
                    output.append(lesson)
                output.sort(key=encode)
                db.execute("""INSERT INTO observations(file_id, raw_cell, context, output,
                              archive_records, record_numbers) VALUES(?,?,?,?,?,?)""",
                           (file_id, key[-1], encode(dict(zip(CONTEXT[:-1], key[:-1]))),
                            encode(output), encode([row for _, row in rows]), encode([n for n, _ in rows])))
            return len(grouped)

    def import_aliases(self, aliases, source):
        with self.connect() as db:
            for kind in ("teachers", "subjects", "groups", "classrooms"):
                for spelling, target in aliases.get(kind, {}).items():
                    db.execute("INSERT OR IGNORE INTO aliases VALUES(?,?,?,?)",
                               (kind, str(spelling), str(target), source))

    def confirm(self, raw_cell, context, lessons, reviewer, evidence, _db=None):
        """Explicit confirmation only. Annotation extraction is not inferred here.

        Each lesson may contain annotations=[{kind, text, raw}], and diagnostics
        separately. Raw archive notes are retained in archive_records instead.
        """
        if not raw_cell or not reviewer.strip() or not evidence.strip():
            raise ValueError("Raw text, reviewer and evidence are required")
        if not isinstance(context, dict) or not context.get("sheet_name") or not context.get("group"):
            raise ValueError("Exact sheet_name and group context are required")
        if not isinstance(lessons, list):
            raise ValueError("A lesson list is required (empty explicitly means no lessons)")
        for lesson in lessons:
            if not isinstance(lesson, dict):
                raise ValueError('Each lesson must be an object')
            allowed = {'subject', 'teacher', 'classroom', 'part', 'subgroup', 'annotations', 'diagnostics'}
            if set(lesson) - allowed:
                raise ValueError('Unexpected lesson fields')
            if not {"subject", "teacher", "classroom", "part", "subgroup"} <= lesson.keys():
                raise ValueError("Missing lesson fields")
            for key in ("part", "subgroup"):
                if type(lesson[key]) is not int or lesson[key] < 0:
                    raise ValueError(f"{key} must be a nonnegative integer")
            for key in ('subject', 'teacher', 'classroom'):
                if lesson[key] is not None and not isinstance(lesson[key], str):
                    raise ValueError(f'{key} must be text or null')
            if not isinstance(lesson.get('diagnostics', []), list) or any(
                not isinstance(value, str) for value in lesson.get('diagnostics', [])
            ):
                raise ValueError('Invalid diagnostics')
            annotations = lesson.get("annotations", [])
            if not isinstance(annotations, list) or any(
                not isinstance(a, dict) or not {"kind", "text", "raw"} <= a.keys()
                or any(not isinstance(a[k], str) for k in ("kind", "text", "raw"))
                for a in annotations
            ):
                raise ValueError("Invalid annotations")
        # Output order does not create a false conflict; duplicates are retained.
        output = encode(sorted(lessons, key=encode))
        if _db is not None:
            _db.execute('INSERT OR IGNORE INTO confirmed_corrections '
                        '(raw_cell,context,output,reviewer,evidence,confirmed_at) VALUES(?,?,?,?,?,?)',
                        (raw_cell, encode(context), output, reviewer, evidence, utc_now()))
            return
        with self.connect() as db:
            db.execute("""INSERT OR IGNORE INTO confirmed_corrections
                (raw_cell,context,output,reviewer,evidence,confirmed_at) VALUES(?,?,?,?,?,?)""",
                       (raw_cell, encode(context), output, reviewer, evidence, utc_now()))

    def lookup_confirmed(self, raw_cell, context):
        with self.connect() as db:
            rows = db.execute("SELECT DISTINCT output FROM confirmed_corrections WHERE raw_cell=? AND context=? AND id NOT IN (SELECT correction_id FROM correction_revocations)",
                              (raw_cell, encode(context))).fetchall()
        if len(rows) != 1:
            return {"status": "conflict" if rows else "missing", "lessons": None}
        return {"status": "confirmed", "lessons": json.loads(rows[0]["output"])}

    def lookup_applicable(self, raw_cell, context):
        """Match explicitly scoped confirmations; conflicts never use last-write-wins."""
        with self.connect() as db:
            rows = db.execute('SELECT id,context,output FROM confirmed_corrections WHERE raw_cell=? AND id NOT IN (SELECT correction_id FROM correction_revocations)',
                              (raw_cell,)).fetchall()
        matches = [row for row in rows if all(str(context.get(k, '')) == str(v)
                   for k, v in json.loads(row['context']).items())]
        outputs = {row['output'] for row in matches}
        return {'status': 'conflict' if len(outputs) > 1 else 'confirmed' if outputs else 'missing',
                'lessons': json.loads(next(iter(outputs))) if len(outputs) == 1 else None,
                'correction_ids': [row['id'] for row in matches]}

    def correction(self, correction_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM confirmed_corrections WHERE id=?', (correction_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown correction ID')
        return dict(row)

    def revoke(self, correction_id, reviewer, reason):
        if not reviewer.strip() or not reason.strip():
            raise ValueError('Reviewer and revocation reason are required')
        self.correction(correction_id)
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO correction_revocations VALUES(?,?,?,?)',
                       (correction_id, reviewer, reason, utc_now()))

    def stats(self):
        with self.connect() as db:
            result = {table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                      for table in ("archive_files", "observations", "aliases", "confirmed_corrections", "catalog_snapshots", "sync_failures")}
            result["unique_raw_cells"] = db.execute("SELECT COUNT(DISTINCT raw_cell) FROM observations").fetchone()[0]
        return result

    def subject_names(self):
        """Observed base spellings are hints, not confirmed entity identities."""
        from lesson_annotations import extract_annotations
        subjects = set()
        with self.connect() as db:
            rows = db.execute("SELECT DISTINCT output FROM observations").fetchall()
        for row in rows:
            for lesson in json.loads(row['output']):
                subject, _, _ = extract_annotations(lesson.get('subject') or '')
                if subject:
                    subjects.add(subject)
        return frozenset(subjects)
