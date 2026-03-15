from dataclasses import dataclass, field
from typing import Any, cast

from unsible.marked_yaml import MarkedDict, MarkedStr
from unsible.modules import (
    DebugArgs,
    get_module_info,
)
from unsible.partial_evaluation import RuntimeTemplate
from unsible.task_def import extract_module


@dataclass(frozen=True, slots=True)
class BlockTask:
    module: str
    args: "TaskArgs"
    when: bool | RuntimeTemplate | list[Any] = True
    register: str | None = None
    loop: list[Any] | str | None = None
    loop_var: str = "item"
    check_mode: bool | None = None
    name: str | None = None
    role: str | None = None


@dataclass(frozen=True, slots=True)
class BlockArgs:
    tasks: list[BlockTask]


@dataclass(frozen=True, slots=True)
class IncludeTasksArgs:
    file: str
    tasks: list[BlockTask]


@dataclass(frozen=True, slots=True)
class IncludeRoleArgs:
    name: str
    tasks_from: str | None = None
    tasks: list[BlockTask] | None = None


@dataclass(frozen=True, slots=True)
class ResolvedTask:
    module: str
    args: Any
    when: bool | RuntimeTemplate | list[Any]
    register: str | None
    loop: list[Any] | str | None = None
    loop_var: str = "item"
    check_mode: bool | None = None
    name: str | None = None
    role: str | None = None
    notify: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ResolvedHandler:
    name: str
    listen: list[str]
    module: str
    args: Any
    role: str | None = None
    source_file: str = ""


TaskArgs = Any


def _split_args_respecting_jinja(args_str: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    jinja_depth = 0
    in_quote: str | None = None
    i = 0
    s = args_str

    while i < len(s):
        ch = s[i]
        two = s[i : i + 2]

        if jinja_depth > 0:
            current.append(ch)
            if two in ("}}", "%}"):
                jinja_depth -= 1
                if i + 1 < len(s):
                    current.append(s[i + 1])
                i += 2
                continue
        elif in_quote:
            current.append(ch)
            if ch == in_quote:
                in_quote = None
        elif two in ("{{", "{%"):
            jinja_depth += 1
            current.append(ch)
            if i + 1 < len(s):
                current.append(s[i + 1])
            i += 2
            continue
        elif ch in ('"', "'"):
            current.append(ch)
            in_quote = ch
        elif ch.isspace():
            if current:
                parts.append("".join(current))
                current = []
        else:
            current.append(ch)

        i += 1

    if current:
        parts.append("".join(current))

    return parts


def parse_module_string_args(module: str, args_str: MarkedStr) -> MarkedDict:
    mark = args_str.mark
    emark = args_str.end_mark
    ms = lambda s: MarkedStr(s, mark, emark)
    md = lambda d: MarkedDict(d, mark, emark, ())

    if module in ("include_tasks", "import_tasks"):
        return md({ms("file"): args_str})
    if module in ("include_vars", "service_facts", "setup"):
        return md({})
    if module == "meta":
        return md({ms("msg"): args_str})

    info = get_module_info(module)
    if info and info.string_args:
        return md(
            {
                ms(k): MarkedStr(v, mark, emark) if isinstance(v, str) else v
                for k, v in info.string_args(args_str).items()
            }
        )

    parts = _split_args_respecting_jinja(args_str)
    result: MarkedDict = md({})
    for part in parts:
        if "=" in part:
            key, value = part.split("=", 1)
            if value and len(value) >= 2 and value[0] in ('"', "'") and value[-1] == value[0]:
                value = value[1:-1]
            result[ms(key)] = ms(value)
        else:
            raise ValueError(f"Invalid key=value pair: {part}, for module {module} with args {args_str}")
    return result


def parse_args(module: str, args: dict[str, Any] | str | list | None) -> TaskArgs:
    assert args is not None

    if isinstance(args, MarkedStr):
        args = parse_module_string_args(module, args)

    if isinstance(args, list):
        match module:
            case "block":
                parsed_tasks = []
                for task_def in args:
                    modules = extract_module(task_def)
                    if len(modules) != 1:
                        raise ValueError(f"Expected exactly one module in block task, got {len(modules)}")
                    task_module, module_key = modules[0]
                    task_args_raw = task_def.get(module_key, {})
                    task_args = parse_args(task_module, task_args_raw)
                    block_task = BlockTask(
                        module=task_module,
                        args=task_args,
                        when=task_def.get("when", True),
                        register=task_def.get("register"),
                        loop=task_def.get("loop"),
                        loop_var=task_def.get("loop_var", "item"),
                    )
                    parsed_tasks.append(block_task)
                return BlockArgs(tasks=parsed_tasks)
            case _:
                raise ValueError(f"Cannot handle list args for module {module}")

    assert isinstance(args, dict), f"args must be dict at this point, got {type(args)} {module}"

    match module:
        case "block":
            return BlockArgs(**args)
        case "include_tasks" | "import_tasks":
            if "tasks" not in args:
                args = {**args, "tasks": []}
            return IncludeTasksArgs(**args)
        case "include_role":
            return IncludeRoleArgs(
                name=args["name"],
                tasks_from=args.get("tasks_from"),
                tasks=args.get("tasks"),
            )

    info = get_module_info(module)
    if not info:
        return DebugArgs.from_dict({})

    cls = info.args_type
    if hasattr(cls, "from_dict"):
        from_dict = cast(Any, cls.from_dict)
        return from_dict(args)
    return cls(**args)
