import tempfile
import unittest
from pathlib import Path

from knowledge_store import KnowledgeStore
from repositories import TeacherRepository, ClassroomRepository


class ExclusionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'knowledge.sqlite3'
        self.store = KnowledgeStore(self.path)
        self.room = dict(id=1, title='14097')
        self.store.save_catalog('api', 'classrooms', [self.room])

    def test_exclusion_survives_new_snapshot_and_restore_keeps_history(self):
        self.store.set_catalog_excluded('api/', 'classrooms', 1, True, 'owner', 'confirmed typo')
        self.store.save_catalog('api', 'classrooms', [self.room])
        repo = ClassroomRepository(store=self.store, source='api')
        self.assertTrue(repo.load_local())
        self.assertFalse(repo.is_exists('14097'))
        self.assertEqual(self.store.load_catalog('api', 'classrooms')['items'], [self.room])
        self.store.set_catalog_excluded('api', 'classrooms', 1, False, 'owner', 'reconsidered')
        repo.load_local()
        self.assertTrue(repo.is_exists('14097'))
        self.assertEqual(len(self.store.catalog_exclusion_history('api', 'classrooms')), 2)
        self.assertEqual(self.store.catalog_exclusions('api', 'classrooms'), {})

    def test_source_resource_and_supplement_are_scoped(self):
        self.store.set_catalog_excluded('api', 'classrooms', 1, True, 'owner', 'typo')
        self.store.save_catalog('other', 'classrooms', [self.room])
        repo = ClassroomRepository(store=self.store, source='other')
        repo.load_local()
        self.assertTrue(repo.is_exists('14097'))
        source = TeacherRepository.SUPPLEMENT_SOURCE
        teacher = dict(id=-1, full_name='Иванов Иван Иванович', short_name='Иванов И.И.')
        self.store.save_catalog(source, 'teachers', [teacher])
        self.store.set_catalog_excluded(source, 'teachers', -1, True, 'owner', 'duplicate')
        repo = TeacherRepository(store=self.store, source='api')
        repo.load_local()
        self.assertFalse(repo.is_exists('Иванов И.И.'))

    def test_unknown_id_or_empty_reason_not_recorded(self):
        with self.assertRaises(ValueError):
            self.store.set_catalog_excluded('api', 'classrooms', 99, True, 'owner', 'typo')
        with self.assertRaises(ValueError):
            self.store.set_catalog_excluded('api', 'classrooms', 1, True, 'owner', ' ')
        self.assertEqual(self.store.catalog_exclusion_history('api', 'classrooms'), [])

    def test_schema_upgrade_preserves_snapshots(self):
        with self.store.connect() as db:
            db.execute('DROP TABLE catalog_exclusion_events')
            db.execute('PRAGMA user_version = 2')
        migrated = KnowledgeStore(self.path)
        self.assertEqual(migrated.load_catalog('api', 'classrooms')['items'], [self.room])
        with migrated.connect() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 3)
