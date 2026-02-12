from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class SetFactResult(TaskResult):
    ansible_facts: dict[str, Any]


@dataclass(frozen=True, slots=True)
class SetFactArgs:
    facts: dict[str, Any]

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        if "facts" in data:
            return cls(facts=data["facts"])
        return cls(facts=data)
