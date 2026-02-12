from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IncludeTasksArgs:
    file: str
