from dataclasses import dataclass

from unsible.lib import TaskResult


class ScriptResult(TaskResult):
    rc: int
    stdout: str
    stderr: str


@dataclass
class ScriptArgs:
    src: str
