from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class PartedResult(TaskResult):
    disk: dict[str, Any]
    partitions: list[dict[str, Any]]
    script: str


@dataclass(frozen=True, slots=True)
class PartedArgs:
    device: str
    number: int | None = None
    state: str | None = None
    part_type: str | None = None
    part_start: str = "0%"
    part_end: str = "100%"
    label: str = "msdos"
    fs_type: str | None = None
    flags: list[str] | None = None
    align: str = "optimal"
    unit: str = "KiB"
    name: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(
            device=data["device"],
            number=data.get("number"),
            state=data.get("state"),
            part_type=data.get("part_type"),
            part_start=data.get("part_start", "0%"),
            part_end=data.get("part_end", "100%"),
            label=data.get("label", "msdos"),
            fs_type=data.get("fs_type"),
            flags=data.get("flags"),
            align=data.get("align", "optimal"),
            unit=data.get("unit", "KiB"),
            name=data.get("name"),
        )
