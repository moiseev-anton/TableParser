from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True, frozen=True)
class TeacherDTO:
    id: int
    full_name: str
    short_name: str
    endpoint: Optional[str] = None

    @property
    def display_name(self):
        return self.full_name

    @property
    def button_name(self):
        return self.short_name

    @classmethod
    def from_jsonapi(cls, t: "ResourceObject") -> "TeacherDTO":
        return cls(
            id=int(t.id),
            full_name=t.full_name,
            short_name=t.short_name,
            endpoint=getattr(t, "endpoint", None),
        )

@dataclass(slots=True, frozen=True)
class ClassroomDTO:
    id: int
    title: str

    @property
    def display_name(self):
        return self.title

    @property
    def button_name(self):
        return self.title

    @classmethod
    def from_jsonapi(cls, t: "ResourceObject") -> "ClassroomDTO":
        return cls(
            id=int(t.id),
            title=t.title,
        )
