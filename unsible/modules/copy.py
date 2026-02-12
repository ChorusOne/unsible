from dataclasses import dataclass

from unsible.lib import TaskResult


class CopyResult(TaskResult):
    dest: str


@dataclass(frozen=True, slots=True)
class CopyArgs:
    dest: str
    src: str | None = None
    content: str | None = None
    mode: str | int | None = None
    owner: str | None = None
    group: str | None = None
    remote_src: bool = False
    force: bool = True
    backup: bool = False
    validate: str | None = None
