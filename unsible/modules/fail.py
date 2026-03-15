from dataclasses import dataclass
from typing import Any

from minijinja import Environment

from unsible.lib import TaskResult


class FailResult(TaskResult):
    pass


@dataclass(frozen=True, slots=True)
class FailArgs:
    msg: str = "Failed as requested from task"

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        msg = data.get("msg", "Failed as requested from task")
        return cls(msg=msg)

    def resolve(self, context: dict, jinja_env: Environment) -> "FailArgs":
        return self
