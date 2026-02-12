from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class CommandResult(TaskResult):
    rc: int
    stdout: str
    stderr: str
    stdout_lines: list[str]
    stderr_lines: list[str]


@dataclass(frozen=True, slots=True)
class CommandArgs:
    cmd: str | None = None
    _raw_params: str | None = None
    argv: list[str] | None = None
    creates: str | None = None

    def get_command(self) -> str | list[str]:
        if self.argv:
            return self.argv
        return self.cmd or self._raw_params or ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(
            cmd=data.get("cmd"), _raw_params=data.get("_raw_params"), argv=data.get("argv"), creates=data.get("creates")
        )
