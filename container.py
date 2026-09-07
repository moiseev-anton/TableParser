from datetime import datetime, timezone
from types import SimpleNamespace

from config.settings import settings
from knowledge_store import KnowledgeStore
from repositories import TeacherRepository, ClassroomRepository
from services import TeacherService, ClassroomService


def build(api_base_url: str, *, db_path=None) -> SimpleNamespace:
    """Build offline services. Catalog refresh is an explicit separate command."""
    store = KnowledgeStore(db_path if db_path is not None else settings.KNOWLEDGE_DB)
    ctx = SimpleNamespace(api_client=None, store=store, teacher_service=None, classroom_service=None)
    for repo_type, service_type, attribute in (
        (TeacherRepository, TeacherService, "teacher_service"),
        (ClassroomRepository, ClassroomService, "classroom_service"),
    ):
        repo = repo_type(store=store, source=api_base_url or "")
        if repo.load_local():
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(repo.cached_at)).total_seconds()
            freshness = " (устарел)" if age > settings.CATALOG_MAX_AGE_HOURS * 3600 else ""
            print(f"Локальный справочник {repo.resource_name}: {len(repo.items)}; {repo.cached_at}{freshness}")
            setattr(ctx, attribute, service_type(repo))
        else:
            print(f"Нет локального справочника {repo.resource_name}. Выполните: python knowledge.py sync")
    ctx.parser_context = {
        'known_subjects': store.subject_names(),
        'known_classrooms': tuple(item.title for item in ctx.classroom_service.repo.items)
            if ctx.classroom_service else (),
    }
    return ctx
