from typing import Dict, List, Optional

from jsonapi_client import Session
from jsonapi_client.document import Document

from dto import TeacherDTO


class JsonApiTeacherRepository:
    """Низкоуровневый репозиторий для общения с API"""
    resource_name = "teachers"

    def __init__(self, api_client: Session):
        self.api_client = api_client

    def get_all(self) -> List[TeacherDTO]:
        document: Document = self.api_client.get(self.resource_name)
        return [
            TeacherDTO.from_jsonapi(res)
            for res in document.resources
        ]


class TeacherRepository:
    """Синглтон-репозиторий с кэшированием"""
    _instance = None
    _teachers: tuple[TeacherDTO, ...] = ()
    _by_short_name: Dict[str, TeacherDTO] = {}

    def __new__(cls, api_client: Optional[Session] = None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            if api_client:
                cls._instance._api_repo = JsonApiTeacherRepository(api_client)
        return cls._instance

    def refresh(self):
        """Загружает всех учителей из API и обновляет кэш"""
        if not hasattr(self, '_api_repo'):
            raise RuntimeError("TeacherRepository не инициализирован с api_client")

        teachers = self._api_repo.get_all()

        self._teachers = tuple(teachers)
        self._by_short_name = {
            t.short_name.strip(): t for t in teachers if t.short_name
        }

        print(f"✓ Загружено {len(teachers)} учителей")

    def get_by_short_name(self, short_name: str) -> Optional[TeacherDTO]:
        """Возвращает TeacherDTO по shortName"""
        if not short_name:
            return None
        return self._by_short_name.get(short_name.strip())

    def exists(self, short_name: str) -> bool:
        """Проверяет, существует ли учитель по shortName"""
        return short_name.strip() in self._by_short_name if short_name else False

    @property
    def all_teachers(self) -> tuple[TeacherDTO, ...]:
        return self._teachers
