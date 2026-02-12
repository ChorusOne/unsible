from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class FileResult(TaskResult):
    path: str


@dataclass(frozen=True, slots=True)
class FileArgs:
    path: str
    state: str = "file"
    mode: str | int | None = None
    owner: str | None = None
    group: str | None = None
    recurse: bool = False
    src: str | None = None
    force: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        path = data.get("path", data.get("dest"))
        if not path:
            raise TypeError(f"'path' or 'dest' parameter is required, got {data}")
        return cls(
            path=path,
            state=data.get("state", "file"),
            mode=data.get("mode"),
            owner=data.get("owner"),
            group=data.get("group"),
            recurse=data.get("recurse", False),
            src=data.get("src"),
            force=data.get("force", False),
        )
