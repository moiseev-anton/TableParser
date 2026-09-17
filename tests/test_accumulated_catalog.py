import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from knowledge_store import KnowledgeStore
from repositories import TeacherRepository, ClassroomRepository


class AccumulatedCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = KnowledgeStore(Path(tmp.name) / 'knowledge.sqlite3')
        self.a = dict(id=1, full_name='Иванов Иван Иванович', short_name='Иванов И.И.')
        self.b = dict(id=2, full_name='Петров Пётр Петрович', short_name='Петров П.П.')

    def test_missing_teacher_survives_reload_and_return(self):
        self.store.save_catalog('api', 'teachers', [self.a, self.b])
        self.store.save_catalog('api', 'teachers', [self.b])
        repo = TeacherRepository(store=self.store, source='api')
        repo.load_local()
        self.assertTrue(repo.is_exists('Иванов И.И.'))
        self.assertFalse(repo.catalog_provenance[1]['present_in_latest'])
        self.assertEqual(self.store.load_catalog('api', 'teachers')['items'], [self.b])
        self.store.save_catalog('api', 'teachers', [self.a, self.b])
        repo.load_local()
        self.assertEqual(len(repo.items), 2)
        self.assertTrue(repo.catalog_provenance[1]['present_in_latest'])

    def test_same_id_rename_replaces_old_name_and_sources_are_isolated(self):
        self.store.save_catalog('api', 'teachers', [self.a])
        changed = dict(self.a, full_name='Иванова Ирина Ивановна', short_name='Иванова И.И.')
        self.store.save_catalog('api', 'teachers', [changed])
        self.store.save_catalog('other', 'teachers', [self.b])
        repo = TeacherRepository(store=self.store, source='api')
        repo.load_local()
        self.assertEqual(len(repo.items), 1)
        self.assertFalse(repo.is_exists('Иванов И.И.'))
        self.assertTrue(repo.is_exists('Иванова И.И.'))

    def test_historical_homonym_is_not_silently_discarded(self):
        self.store.save_catalog('api', 'teachers', [self.a])
        self.store.save_catalog('api', 'teachers', [dict(id=2, full_name='Иванов Илья Игоревич', short_name='Иванов И.И.')])
        repo = TeacherRepository(store=self.store, source='api')
        repo.load_local()
        self.assertEqual(len(repo.items), 2)
        self.assertIsNone(repo.get_by_key('Иванов И.И.'))

    def test_removed_local_supplement_does_not_return_from_history(self):
        source = TeacherRepository.SUPPLEMENT_SOURCE
        self.store.save_catalog(source, 'teachers', [dict(self.a, id=-1), dict(self.b, id=-2)])
        self.store.save_catalog(source, 'teachers', [dict(self.b, id=-2)])
        repo = TeacherRepository(store=self.store, source='api')
        repo.load_local()
        self.assertFalse(repo.is_exists('Иванов И.И.'))
        self.assertTrue(repo.is_exists('Петров П.П.'))

    def test_refresh_accumulates_rooms_and_failure_retains_them(self):
        self.store.save_catalog('api', 'classrooms', [dict(id=1, title='1409')])
        client = Mock()
        resource = Mock()
        resource.id = '2'
        resource.title = '2206'
        client.get.return_value.iterator.return_value = iter([resource])
        repo = ClassroomRepository(client, store=self.store, source='api')
        repo.refresh()
        self.assertTrue(repo.is_exists('1409'))
        self.assertTrue(repo.is_exists('2206'))
        client.get.side_effect = RuntimeError('offline')
        with self.assertRaises(RuntimeError):
            repo.refresh()
        self.assertEqual(len(repo.items), 2)
