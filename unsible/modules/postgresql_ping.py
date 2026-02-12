from dataclasses import dataclass
from typing import Any

from unsible.lib import TaskResult


class PostgresqlPingResult(TaskResult):
    is_available: bool
    server_version: dict[str, Any]


@dataclass(frozen=True, slots=True)
class PostgresqlPingArgs:
    login_host: str | None = None
    login_user: str | None = None
    login_password: str | None = None
    login_db: str | None = None
    port: int | None = None
    login_unix_socket: str | None = None
    ssl_mode: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return cls(
            login_host=data.get("login_host"),
            login_user=data.get("login_user"),
            login_password=data.get("login_password"),
            login_db=data.get("login_db", data.get("db")),
            port=data.get("port"),
            login_unix_socket=data.get("login_unix_socket"),
            ssl_mode=data.get("ssl_mode"),
        )
