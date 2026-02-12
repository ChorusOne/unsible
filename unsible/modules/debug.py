from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class DebugResult(TaskResult):
    pass


@dataclass(frozen=True, slots=True)
class DebugArgs:
    msg: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(msg=data.get("msg", "No message"))
