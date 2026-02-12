from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class GetUrlResult(TaskResult):
    dest: str
    url: str
    status_code: int


@dataclass(frozen=True, slots=True)
class GetUrlArgs:
    url: str
    dest: str
    mode: str | int | None = None
    owner: str | None = None
    group: str | None = None
    checksum: str | None = None
    force: bool = False
    timeout: int = 10
    validate_certs: bool = True
    headers: dict[str, str] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(
            url=data["url"],
            dest=data["dest"],
            mode=data.get("mode"),
            owner=data.get("owner"),
            group=data.get("group"),
            checksum=data.get("checksum"),
            force=data.get("force", False),
            timeout=data.get("timeout", 10),
            validate_certs=data.get("validate_certs", True),
            headers=data.get("headers"),
        )
