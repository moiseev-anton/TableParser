from typing import List

from repositories import TeacherRepository, ClassroomRepository


class BaseService:
    def __init__(self, repo):
        self.repo = repo

    def _enrich(self, lessons: List[dict], key_field: str, known_field: str, label: str) -> List[dict]:
        enriched = []
        unknown = set()

        for lesson in lessons:
            lesson_copy = lesson.copy()
            value = lesson.get(key_field)

            has_value = value is not None and bool(str(value).strip())
            is_known = self.repo.is_exists(value) if has_value else None
            lesson_copy[known_field] = is_known

            if is_known is False:
                unknown.add(value)

            enriched.append(lesson_copy)

        if unknown:
            print(f"\n⚠️  Неизвестных {label}: {len(unknown)}")
            for name in sorted(unknown):
                print(f"   - {name}")

        return enriched


class TeacherService(BaseService):
    def __init__(self, repo: TeacherRepository):
        super().__init__(repo)

    def enrich(self, lessons: List[dict]) -> List[dict]:
        return self._enrich(lessons, key_field='teacher', known_field='teacher_known', label='учителей')


class ClassroomService(BaseService):
    def __init__(self, repo: ClassroomRepository):
        super().__init__(repo)

    def enrich(self, lessons: List[dict]) -> List[dict]:
        return self._enrich(lessons, key_field='classroom', known_field='classroom_known', label='кабинетов')
