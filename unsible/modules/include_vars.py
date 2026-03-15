from dataclasses import dataclass
from typing import Any

from minijinja import Environment

from unsible.lib import TaskResult


class IncludeVarsResult(TaskResult):
    ansible_facts: dict[str, Any]


@dataclass(frozen=True, slots=True)
class IncludeVarsArgs:
    vars: dict[str, Any]

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        if isinstance(data, dict) and "vars" in data:
            return cls(vars=data["vars"])
        return cls(vars={})

    def resolve(self, context: dict, jinja_env: Environment) -> "IncludeVarsArgs":
        return self
