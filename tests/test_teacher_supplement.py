import tempfile
import unittest
from pathlib import Path

from knowledge_store import KnowledgeStore
from repositories import TeacherRepository


class TeacherSupplementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = KnowledgeStore(Path(self.tmp.name)/'knowledge.sqlite3')
        self.store.save_catalog(TeacherRepository.SUPPLEMENT_SOURCE, 'teachers',
            [dict(id=-1, full_name='Иванов Иван Иванович', short_name='Иванов И.И.')])

    def test_supplement_available_without_api_and_survives_refresh(self):
        repo = TeacherRepository(store=self.store,source='test')
        self.assertTrue(repo.load_local())
        self.assertTrue(repo.is_exists('Иванов И.И.'))
        self.store.save_catalog('test','teachers',[dict(id=2,full_name='Петров Петр Петрович',short_name='Петров П.П.')])
        repo.load_local()
        self.assertEqual(len(repo.items),2)
        self.assertEqual(len(self.store.load_catalog('test','teachers')['items']),1)

    def test_reactivated_teacher_uses_api_id_without_duplicate(self):
        self.store.save_catalog('test','teachers',[dict(id=42,full_name='Иванов Иван Иванович',short_name='Иванов И.И.')])
        repo = TeacherRepository(store=self.store,source='test')
        repo.load_local()
        self.assertEqual(len(repo.items),1)
        self.assertEqual(repo.get_by_key('Иванов И.И.').id,42)

    def test_matching_short_names_with_different_full_names_are_ambiguous(self):
        self.store.save_catalog('test','teachers',[dict(id=42,full_name='Иванов Илья Игоревич',short_name='Иванов И.И.')])
        repo = TeacherRepository(store=self.store,source='test')
        repo.load_local()
        self.assertIsNone(repo.get_by_key('Иванов И.И.'))
