from typing import Any, Callable, Dict, Optional, Type
from dataclasses import asdict

from jsonapi_client import Session
from jsonapi_client.document import Document

from dto import TeacherDTO, ClassroomDTO


class BaseRepository:
    """Базовый репозиторий для однотипных ресурсов JSON:API"""

    def __init__(
        self,
        api_client: Session,
        resource_name: str,
        dto_cls: Type[Any],
        key_attr: str,
        key_fn: Optional[Callable[[Any], Optional[str]]] = None,
        store=None,
        source: str = "",
    ) -> None:
        self.api_client = api_client
        self.resource_name = resource_name
        self.dto_cls = dto_cls
        self.key_attr = key_attr
        self.key_fn = key_fn or (lambda dto: getattr(dto, key_attr, None))
        self.store = store
        self.source = source.rstrip('/')
        self.cached_at = None
        self.catalog_provenance = {}

        self._items: tuple[Any, ...] = ()
        self._by_key: Dict[str, Any] = {}

    def refresh(self) -> None:
        """Fetch all pages before committing a new immutable local snapshot."""
        try:
            if self.api_client is None:
                raise ValueError("API client is not configured")
            document: Document = self.api_client.get(self.resource_name)
            items = [self.dto_cls.from_jsonapi(res) for res in document.iterator()]
            self._validate(items)
            if self.store:
                self.store.save_catalog(self.source, self.resource_name, [asdict(item) for item in items])
                self.cached_at = self.store.load_catalog(self.source, self.resource_name)["fetched_at"]
            if self.store:
                self.load_local()
            else:
                self._set_items(items)
        except Exception as error:
            if self.store:
                self.store.record_sync_failure(self.source, self.resource_name, error)
            raise
        print(f"Loaded {len(items)} {self.resource_name}")

    def _validate(self, items):
        if not items:
            raise ValueError("Empty catalog; existing data retained")
        if len({item.id for item in items}) != len(items):
            raise ValueError("Duplicate catalog IDs")
        if any(not isinstance(self.key_fn(item), str) or not self.key_fn(item).strip() for item in items):
            raise ValueError("Missing catalog display name")

    def load_local(self) -> bool:
        snapshot = self.store.load_accumulated_catalog(self.source, self.resource_name) if self.store else None
        if snapshot is None:
            return False
        items = [self.dto_cls(**row) for row in snapshot["items"]]
        self._validate(items)
        self._set_items(items)
        self.cached_at = snapshot["fetched_at"]
        self.catalog_provenance = snapshot['provenance']
        return True

    def _set_items(self, items):
        items = self._filter_excluded(items, self.source)
        self._items = tuple(items)
        self._by_key = {}
        ambiguous = set()
        for it in items:
            raw_key = self.key_fn(it)
            if raw_key and isinstance(raw_key, str):
                key = raw_key.strip()
                if key:
                    if key in self._by_key:
                        ambiguous.add(key)
                    self._by_key[key] = it
        for key in ambiguous:
            self._by_key.pop(key, None)

    def _filter_excluded(self, items, source):
        excluded = self.store.catalog_exclusions(source, self.resource_name) if self.store else {}
        return [item for item in items if item.id not in excluded]

    def get_by_key(self, key: str) -> Optional[Any]:
        if not key:
            return None
        return self._by_key.get(key.strip())

    def is_exists(self, key: str) -> bool:
        return key.strip() in self._by_key if key else False

    @property
    def items(self) -> tuple[Any, ...]:
        return self._items



class TeacherRepository(BaseRepository):
    SUPPLEMENT_SOURCE = 'local:owner-provided-teachers'

    def __init__(self, api_client: Session = None, *, store=None, source="") -> None:
        super().__init__(api_client, "teachers", TeacherDTO, "short_name", store=store, source=source)

    def get_by_short_name(self, short_name: str) -> Optional[TeacherDTO]:
        return self.get_by_key(short_name)

    def _set_items(self, items):
        # Local records have negative IDs, never EazyClass IDs. Keep API snapshots
        # unchanged so refreshing them cannot remove the owner's supplement.
        snapshot = self.store.load_catalog(self.SUPPLEMENT_SOURCE, 'teachers') if self.store else None
        items = self._filter_excluded(items, self.source)
        merged = list(items)
        full_names = {' '.join(item.full_name.split()).casefold() for item in items}
        if snapshot:
            excluded = self.store.catalog_exclusions(self.SUPPLEMENT_SOURCE, 'teachers')
            for row in snapshot['items']:
                if row['id'] in excluded:
                    continue
                item = TeacherDTO(**row)
                if item.id >= 0:
                    raise ValueError('Supplement teacher IDs must be local negative IDs')
                if ' '.join(item.full_name.split()).casefold() not in full_names:
                    merged.append(item)
        super()._set_items(merged)

    def load_local(self):
        if super().load_local():
            return True
        snapshot = self.store.load_catalog(self.SUPPLEMENT_SOURCE, 'teachers') if self.store else None
        if snapshot:
            self._set_items([])
            self.cached_at = snapshot['fetched_at']
            return bool(self.items)
        return False


class ClassroomRepository(BaseRepository):
    def __init__(self, api_client: Session = None, *, store=None, source="") -> None:
        super().__init__(api_client, "classrooms", ClassroomDTO, "title", store=store, source=source)

    def get_by_title(self, title: str) -> Optional[ClassroomDTO]:
        return self.get_by_key(title)
