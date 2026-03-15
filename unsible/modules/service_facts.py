from dataclasses import dataclass
from typing import Any

from minijinja import Environment

from unsible.lib import TaskResult


class ServiceFactsResult(TaskResult):
    ansible_facts: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ServiceFactsArgs:
    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls()

    def resolve(self, context: dict, jinja_env: Environment) -> "ServiceFactsArgs":
        return ServiceFactsArgs()
