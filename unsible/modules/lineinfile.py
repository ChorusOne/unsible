from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class LineinfileResult(TaskResult):
    pass


@dataclass(frozen=True, slots=True)
class LineinfileArgs:
    path: str
    line: str | None = None
    regexp: str | None = None
    state: str = "present"
    insertafter: str | None = None
    insertbefore: str | None = None
    create: bool = False
    backup: bool = False
    backrefs: bool = False
    mode: str | int | None = None
    owner: str | None = None
    group: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        path = data.get("path", data.get("dest"))
        if not path:
            raise TypeError(f"'path' or 'dest' parameter is required, got {data}")
        return cls(
            path=path,
            line=data.get("line"),
            regexp=data.get("regexp"),
            state=data.get("state", "present"),
            insertafter=data.get("insertafter"),
            insertbefore=data.get("insertbefore"),
            create=data.get("create", False),
            backup=data.get("backup", False),
            backrefs=data.get("backrefs", False),
            mode=data.get("mode"),
            owner=data.get("owner"),
            group=data.get("group"),
        )
