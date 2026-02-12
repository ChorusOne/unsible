from dataclasses import dataclass

from unsible.lib import TaskResult


class ScriptResult(TaskResult):
    rc: int
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class ScriptArgs:
    src: str
