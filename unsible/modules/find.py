from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class FindResult(TaskResult):
    files: list[dict[str, Any]]
    matched: int


@dataclass(frozen=True, slots=True)
class FindArgs:
    paths: str | list[str]
    excludes: str | list[str] | None = None
    patterns: str | list[str] | None = None
    recurse: bool = False
    file_type: str = "file"

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(
            paths=data["paths"],
            excludes=data.get("excludes"),
            patterns=data.get("patterns"),
            recurse=data.get("recurse", False),
            file_type=data.get("file_type", "file"),
        )
