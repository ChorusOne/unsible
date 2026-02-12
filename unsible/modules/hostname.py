from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class HostnameResult(TaskResult):
    name: str


@dataclass(frozen=True, slots=True)
class HostnameArgs:
    name: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        name = data.get("name")
        if not name:
            raise ValueError("hostname module requires 'name' parameter")
        return cls(name=name)
