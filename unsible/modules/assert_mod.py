from dataclasses import dataclass
from typing import Any

from minijinja import Environment

from unsible.lib import TaskResult


class AssertResult(TaskResult):
    pass


@dataclass(frozen=True, slots=True)
class AssertArgs:
    that: list[str]
    fail_msg: str | None = None
    success_msg: str | None = None
    quiet: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        that = data.get("that", [])
        if isinstance(that, str):
            that = [that]

        fail_msg = data.get("fail_msg") or data.get("msg")
        success_msg = data.get("success_msg")
        quiet = data.get("quiet", False)

        return cls(that=that, fail_msg=fail_msg, success_msg=success_msg, quiet=quiet)

    def resolve(self, context: dict, jinja_env: Environment) -> "AssertArgs":
        return self
