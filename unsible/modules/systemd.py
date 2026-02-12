from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class SystemdResult(TaskResult):
    name: str | None


@dataclass(frozen=True, slots=True)
class SystemdArgs:
    name: str | None = None
    state: str | None = None
    enabled: bool | None = None
    masked: bool | None = None
    daemon_reload: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(
            name=data.get("name"),
            state=data.get("state"),
            enabled=data.get("enabled"),
            masked=data.get("masked"),
            daemon_reload=data.get("daemon_reload", False),
        )
