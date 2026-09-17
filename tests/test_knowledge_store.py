import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from container import build
from knowledge_store import KnowledgeStore
from repositories import ClassroomRepository, TeacherRepository


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = KnowledgeStore(self.root / "knowledge.sqlite3")

    def api(self, resources):
        return SimpleNamespace(get=lambda _: SimpleNamespace(iterator=lambda: iter(resources)))

    def test_catalog_reload_versions_and_source_isolation(self):
        repo = ClassroomRepository(self.api([SimpleNamespace(id="1", title="100")]), store=self.store, source="api")
        repo.refresh()
        repo.api_client = self.api([SimpleNamespace(id="2", title="200")])
        repo.refresh()
        loaded = ClassroomRepository(store=self.store, source="api/")
        self.assertTrue(loaded.load_local())
        self.assertTrue(loaded.is_exists("200"))
        self.assertTrue(loaded.is_exists("100"))  # Absent from latest API response, retained in history.
        self.assertIsNotNone(loaded.cached_at)
        self.assertEqual(self.store.stats()["catalog_snapshots"], 2)
        self.assertFalse(ClassroomRepository(store=self.store, source="another-api").load_local())

    def test_failed_later_page_and_empty_response_preserve_snapshot(self):
        repo = ClassroomRepository(self.api([SimpleNamespace(id="1", title="100")]), store=self.store, source="api")
        repo.refresh()
        def pages():
            yield SimpleNamespace(id="2", title="200")
            raise ConnectionError("second page failed")
        repo.api_client = SimpleNamespace(get=lambda _: SimpleNamespace(iterator=pages))
        with self.assertRaises(ConnectionError):
            repo.refresh()
        self.assertTrue(repo.is_exists("100"))
        repo.api_client = self.api([])
        with self.assertRaises(ValueError):
            repo.refresh()
        self.assertEqual(self.store.stats()["catalog_snapshots"], 1)
        self.assertEqual(self.store.stats()["sync_failures"], 2)
        self.assertEqual(self.store.load_catalog("api", "classrooms")["items"][0]["title"], "100")

    def test_duplicate_names_are_ambiguous(self):
        repo = TeacherRepository(self.api([
            SimpleNamespace(id="1", full_name="Первый", short_name="Иванов И.И."),
            SimpleNamespace(id="2", full_name="Второй", short_name="Иванов И.И."),
        ]), store=self.store, source="api")
        repo.refresh()
        self.assertEqual(len(repo.items), 2)
        self.assertIsNone(repo.get_by_short_name("Иванов И.И."))

    def test_build_does_not_contact_api_and_uses_stale_data(self):
        self.store.save_catalog("api", "classrooms", [{"id": 1, "title": "100"}])
        with self.store.connect() as db:
            db.execute("UPDATE catalog_snapshots SET fetched_at='2020-01-01T00:00:00+00:00'")
        with patch("jsonapi_client.Session", side_effect=AssertionError("network forbidden")):
            output = io.StringIO()
            with redirect_stdout(output):
                ctx = build("api", db_path=self.store.path)
        self.assertIn("устарел", output.getvalue())
        self.assertIsNone(ctx.teacher_service)
        self.assertTrue(ctx.classroom_service.repo.is_exists("100"))

    def test_import_is_idempotent_and_preserves_unreviewed_source(self):
        path = self.root / "archive.csv"
        row = dict(date="2026-01-01", lesson_number="1", part="0", subject="Физика (СР)",
                   teacher="Иванов И.И.", group="А", subgroup="0", classroom="100",
                   raw_cell="Физика (СР)\nИванов И.И. (100)", sheet_name="1 курс", notes="technical")
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(row))
            writer.writeheader()
            writer.writerow(row)
        self.assertEqual(self.store.import_archive_file(path), 1)
        self.assertEqual(self.store.import_archive_file(path), 0)
        self.assertEqual(self.store.stats()["observations"], 1)
        with self.store.connect() as db:
            observed = db.execute("SELECT * FROM observations").fetchone()
        self.assertEqual(observed["label_status"], "unreviewed")
        self.assertIn("technical", observed["archive_records"])
        self.assertEqual(self.store.lookup_confirmed(row["raw_cell"], {"group": "А", "sheet_name": "1 курс"})["status"], "missing")
        path.write_text("bad\nrow\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.import_archive_file(path)
        self.assertEqual(self.store.stats()["archive_files"], 1)

    def test_explicit_corrections_annotations_context_and_conflict(self):
        context = {"group": "А", "sheet_name": "1 курс"}
        lesson = dict(subject="Физика", teacher="Иванов И.И.", classroom="100", part=1, subgroup=0,
                      annotations=[dict(kind="self_study", text="Самостоятельная работа", raw="СР 1ч")],
                      diagnostics=[])
        for _ in range(2):
            self.store.confirm("raw", context, [lesson], "owner", "manual review")
        self.assertEqual(self.store.stats()["confirmed_corrections"], 1)
        self.assertEqual(self.store.lookup_confirmed("raw", context)["lessons"], [lesson])
        self.assertEqual(self.store.lookup_confirmed("raw", dict(context, group="Б"))["status"], "missing")
        self.store.confirm("raw", context, [dict(lesson, classroom="200")], "owner", "different review")
        self.assertEqual(self.store.lookup_confirmed("raw", context)["status"], "conflict")

    def test_invalid_confirmation_not_saved(self):
        with self.assertRaises(ValueError):
            self.store.confirm("raw", {}, [], "", "")
        self.assertEqual(self.store.stats()["confirmed_corrections"], 0)

    def test_import_new_csv_preserves_structured_annotations(self):
        import json
        from schedule_csv import write_schedule
        path = self.root / 'new.csv'
        row = dict(date='2026-09-01', lesson_number=1, group='А', sheet_name='1 курс',
                   raw_cell='Физика (СР)', subject='Физика', teacher=None, classroom=None,
                   part=0, subgroup=0, annotations=[dict(kind='self_study', text='Самостоятельная работа', raw='(СР)')],
                   diagnostics=[])
        with path.open('w', encoding='utf-8-sig', newline='') as stream:
            write_schedule(stream, [row])
        self.store.import_archive_file(path)
        with self.store.connect() as db:
            output = json.loads(db.execute('SELECT output FROM observations').fetchone()[0])
        self.assertEqual(output[0]['annotations'], row['annotations'])
        self.assertEqual(output[0]['diagnostics'], [])


if __name__ == "__main__":
    unittest.main()
