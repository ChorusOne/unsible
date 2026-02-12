from dataclasses import dataclass

from unsible.lib import TaskResult


class TemplateResult(TaskResult):
    dest: str


@dataclass(frozen=True, slots=True)
class TemplateArgs:
    src: str
    dest: str
    mode: str | int | None = None
    owner: str | None = None
    group: str | None = None
    backup: bool = False
    validate: str | None = None
    force: bool = True
