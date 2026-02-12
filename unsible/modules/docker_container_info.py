from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class DockerContainerInfoResult(TaskResult):
    containers: list[dict[str, Any]]
    container: dict[str, Any]
    exists: bool


@dataclass(frozen=True, slots=True)
class DockerContainerInfoArgs:
    name: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(name=data["name"])
