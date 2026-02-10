from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class SlurpResult(TaskResult):
    content: str
    encoding: str
    source: str


@dataclass
class SlurpArgs:
    src: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(src=data["src"])
