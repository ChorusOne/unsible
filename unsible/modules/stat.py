from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class StatResult(TaskResult):
    stat: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StatArgs:
    path: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(path=data["path"])
