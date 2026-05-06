from typing import Any, Callable, Dict, Generic, List, Optional, TypeVar

from jsonapi_client import Session
from jsonapi_client.document import Document

from dto import TeacherDTO, ClassroomDTO


T = TypeVar("T")


class JsonApiRepository(Generic[T]):
    """Базовый generic-репозиторий для простых JSON:API коллекций.

    Аргументы:
    - `api_client`: экземпляр `jsonapi_client.Session`
    - `resource_name`: имя ресурса в API
    - `dto_factory`: callable, преобразующий resource -> DTO
    """

    def __init__(self, api_client: Session, resource_name: str, dto_factory: Callable[[Any], T]):
        self.api_client = api_client
        self.resource_name = resource_name
        self.dto_factory = dto_factory

    def get_all(self) -> List[T]:
        document: Document = self.api_client.get(self.resource_name)
        return [self.dto_factory(res) for res in document.resources]


class JsonApiTeacherRepository(JsonApiRepository[TeacherDTO]):
    def __init__(self, api_client: Session):
        super().__init__(api_client, "teachers", TeacherDTO.from_jsonapi)


class JsonApiClassroomRepository(JsonApiRepository[ClassroomDTO]):
    def __init__(self, api_client: Session):
        super().__init__(api_client, "classrooms", ClassroomDTO.from_jsonapi)


class TeacherRepository:
    """Репозиторий учителей с простым in-memory кэшем.

    Репозиторий теперь инстансный — передавайте `api_client` при создании.
    """

    def __init__(self, api_client: Session, api_repo: Optional[JsonApiTeacherRepository] = None):
        self._api_repo = api_repo or JsonApiTeacherRepository(api_client)
        self._teachers: tuple[TeacherDTO, ...] = ()
        self._by_short_name: Dict[str, TeacherDTO] = {}

    def refresh(self) -> None:
        teachers = self._api_repo.get_all()
        self._teachers = tuple(teachers)
        self._by_short_name = {t.short_name.strip(): t for t in teachers if t.short_name and t.short_name.strip()}
        print(f"✓ Загружено {len(teachers)} учителей")

    def get_by_short_name(self, short_name: str) -> Optional[TeacherDTO]:
        if not short_name:
            return None
        return self._by_short_name.get(short_name.strip())

    def is_exists(self, short_name: str) -> bool:
        return short_name.strip() in self._by_short_name if short_name else False

    @property
    def all_teachers(self) -> tuple[TeacherDTO, ...]:
        return self._teachers


class ClassroomRepository:
    """Репозиторий кабинетов с простым in-memory кэшем.

    Инстансный, аналогично `TeacherRepository`.
    """

    def __init__(self, api_client: Session, api_repo: Optional[JsonApiClassroomRepository] = None):
        self._api_repo = api_repo or JsonApiClassroomRepository(api_client)
        self._classrooms: tuple[ClassroomDTO, ...] = ()
        self._by_title: Dict[str, ClassroomDTO] = {}

    def refresh(self) -> None:
        classrooms = self._api_repo.get_all()
        self._classrooms = tuple(classrooms)
        self._by_title = {c.title.strip(): c for c in classrooms if c.title and c.title.strip()}
        print(f"✓ Загружено {len(classrooms)} кабинетов")

    def get_by_title(self, title: str) -> Optional[ClassroomDTO]:
        if not title:
            return None
        return self._by_title.get(title.strip())

    def is_exists(self, title: str) -> bool:
        return title.strip() in self._by_title if title else False

    @property
    def all_classrooms(self) -> tuple[ClassroomDTO, ...]:
        return self._classrooms
