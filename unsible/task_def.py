from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Union, get_args, get_origin, get_type_hints

from unsible.marked_yaml import MarkedDict, MarkedStr

if TYPE_CHECKING:
    from unsible.partial_evaluation import (
        AnalyzedCondition,
        AnalyzedLoop,
        AnalyzedModuleArgs,
        AnalyzedValue,
        TemplateInput,
    )
    from unsible.rule import Rule


@dataclass(frozen=True, slots=True)
class RawTask:
    task_dict: MarkedDict
    source_file: str
    role: str | None = None


# Task directives from Ansible's playbook keyword reference:
# https://docs.ansible.com/projects/ansible/latest/reference_appendices/playbooks_keywords.html#task
NON_MODULE_KEYS = {
    "args",
    "changed_when",
    "delegate_to",
    "diff",
    "environment",
    "failed_when",
    "retries",
    "check_mode",
    "listen",
    "loop",
    "loop_control",
    "name",
    "notify",
    "register",
    "tags",
    "until",
    "delay",
    "async",
    "poll",
    "no_log",
    "run_once",
    "with_fileglob",
    "with_first_found",
    "with_items",
    "with_dict",
    "with_list",
    "ignore_errors",
    "become",
    "become_user",
    "vars",
    "when",
    "any_errors_fatal",
    "become_exe",
    "become_flags",
    "become_method",
    "collections",
    "connection",
    "debugger",
    "delegate_facts",
    "ignore_unreachable",
    "module_defaults",
    "port",
    "remote_user",
    "throttle",
    "timeout",
}


@dataclass(frozen=True, slots=True)
class TaskDefBase:
    source_file: str
    _raw_dict: MarkedDict = field(repr=False)
    role: str | None = None
    name: str | None = None
    when: "list[AnalyzedCondition] | bool" = True
    register: str | None = None
    vars: "dict[str, TemplateInput]" = field(default_factory=dict)
    loop: "AnalyzedLoop" = None
    loop_var: str = "item"
    first_found: "list[AnalyzedValue] | None" = None
    fileglob: "AnalyzedValue | None" = None
    check_mode: bool | None = None
    notify: "list[AnalyzedValue]" = field(default_factory=list)
    failed_when: "list[AnalyzedCondition] | bool" = field(default_factory=list)
    changed_when: "list[AnalyzedCondition] | bool" = field(default_factory=list)
    until: "list[AnalyzedCondition] | bool" = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ModuleTaskDef(TaskDefBase):
    module: str = ""
    module_key: str = ""
    module_args: "AnalyzedModuleArgs" = field(default_factory=lambda: _empty_module_args())


def _empty_module_args() -> "AnalyzedModuleArgs":
    from unsible.partial_evaluation import analyze_structure

    return analyze_structure(MarkedDict({}, None, None, ()))


@dataclass(frozen=True, slots=True)
class BlockTaskDef(TaskDefBase):
    block_tasks: "list[TaskDef]" = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class IncludeTasksDef(TaskDefBase):
    file: str = ""
    is_import: bool = False
    children: "list[TaskDef]" = field(default_factory=list)
    children_source: str = ""


@dataclass(frozen=True, slots=True)
class DynamicIncludeTasksDef(TaskDefBase):
    file: str = ""
    is_import: bool = False


@dataclass(frozen=True, slots=True)
class IncludeRoleDef(TaskDefBase):
    role_name: str = ""
    tasks_from: str | None = None
    children: "list[TaskDef]" = field(default_factory=list)
    handlers: "list[HandlerTaskDef]" = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class IncludeVarsDef(TaskDefBase):
    file: str | None = None


@dataclass(frozen=True, slots=True)
class StaticTemplateSource:
    src: str
    resolved_path: Path | None = None
    template_content: "AnalyzedValue | None" = None


@dataclass(frozen=True, slots=True)
class DynamicTemplateSource:
    src_template: "AnalyzedValue"


@dataclass(frozen=True, slots=True)
class TemplateTaskDef(TaskDefBase):
    source: "StaticTemplateSource | DynamicTemplateSource" = field(default_factory=lambda: StaticTemplateSource(src=""))
    module_key: str = ""
    module_args: "AnalyzedModuleArgs" = field(default_factory=lambda: _empty_module_args())

    @property
    def module(self) -> str:
        return "template"


@dataclass(frozen=True, slots=True)
class HandlerTaskDef:
    name: str
    module: str
    module_key: str
    module_args: "AnalyzedModuleArgs"
    listen: list[str] = field(default_factory=list)
    notify: "list[AnalyzedValue]" = field(default_factory=list)
    loop: "AnalyzedLoop" = None
    loop_var: str = "item"
    when: "list[AnalyzedCondition] | bool" = True
    source_file: str = ""
    role: str | None = None
    _raw_dict: MarkedDict = field(default_factory=lambda: MarkedDict({}, None, None, ()), repr=False)


TaskDef = (
    ModuleTaskDef
    | BlockTaskDef
    | IncludeTasksDef
    | DynamicIncludeTasksDef
    | IncludeRoleDef
    | IncludeVarsDef
    | TemplateTaskDef
)


def parse_tasks(task_dicts: list[MarkedDict], source_file: str, role: str | None = None) -> list[TaskDef]:
    return [parse_task_def(RawTask(td, source_file, role)) for td in task_dicts]


def parse_raw_tasks(raw_tasks: list[RawTask]) -> list[TaskDef]:
    return [parse_task_def(raw) for raw in raw_tasks]


def extract_module(task_dict: MarkedDict) -> list[tuple[str, str]]:
    if "block" in task_dict:
        return [("block", "block")]

    return [(key.removeprefix("ansible.builtin."), key) for key in task_dict.keys() if key not in NON_MODULE_KEYS]


def _normalize_loop(task_dict: MarkedDict) -> tuple[list | str | None, str]:
    loop_var = "item"
    if "loop_control" in task_dict:
        loop_var = task_dict["loop_control"].get("loop_var", "item")

    if "loop" in task_dict:
        return task_dict["loop"], loop_var

    if "with_items" in task_dict:
        return task_dict["with_items"], loop_var

    if "with_list" in task_dict:
        return task_dict["with_list"], loop_var

    if "with_dict" in task_dict:
        dict_value = task_dict["with_dict"]
        if isinstance(dict_value, str):
            if dict_value.startswith("{{") and dict_value.endswith("}}"):
                inner = dict_value[2:-2].strip()
                return f"{{{{ {inner} | dict2items }}}}", loop_var
            else:
                return f"{{{{ {dict_value} | dict2items }}}}", loop_var
        elif isinstance(dict_value, dict):
            return [{"key": k, "value": v} for k, v in dict_value.items()], loop_var
        else:
            return dict_value, loop_var

    return None, loop_var


def _analyze_when(when_clause: Any) -> "list[AnalyzedCondition] | bool":
    from unsible.partial_evaluation import AnalyzedCondition

    if when_clause is True or when_clause is False or when_clause is None:
        return when_clause if when_clause is not None else False
    if isinstance(when_clause, MarkedStr):
        return [AnalyzedCondition.from_string(when_clause)]
    if isinstance(when_clause, list):
        return [AnalyzedCondition.from_string(c) if isinstance(c, MarkedStr) else c for c in when_clause]
    raise TypeError(f"Unsupported when clause type: {type(when_clause).__name__} (value: {when_clause!r})")


def _analyze_optional_condition(raw: Any) -> "list[AnalyzedCondition] | bool":
    from unsible.partial_evaluation import AnalyzedCondition

    if raw is None:
        return []
    if raw is True or raw is False:
        return raw
    if isinstance(raw, MarkedStr):
        return [AnalyzedCondition.from_string(raw)]
    if isinstance(raw, list):
        return [AnalyzedCondition.from_string(c) if isinstance(c, MarkedStr) else c for c in raw]
    raise TypeError(f"Unsupported condition type: {type(raw).__name__} (value: {raw!r})")


def _analyze_vars(vars_dict: MarkedDict) -> "dict[str, TemplateInput]":
    from unsible.partial_evaluation import AnalyzedValue, analyze_structure

    if not vars_dict:
        return {}

    result: dict[str, Any] = {}
    for k, v in vars_dict.items():
        if isinstance(v, str):
            result[k] = AnalyzedValue.from_string(v)
        elif isinstance(v, (MarkedDict, list)):
            result[k] = analyze_structure(v)
        elif isinstance(v, dict):
            raise ValueError("unexpected dict without mark", dict)
        else:
            result[k] = v
    return result


def _compute_condition_paths(args: dict, condition_fields: set[str]) -> set[tuple[str | int, ...]]:
    paths: set[tuple[str | int, ...]] = set()
    for field_name in condition_fields:
        if field_name in args:
            value = args[field_name]
            if isinstance(value, list):
                for i in range(len(value)):
                    paths.add((field_name, i))
            else:
                paths.add((field_name,))
    return paths


def _analyze_module_args(module_args: MarkedDict | MarkedStr | None, module: str) -> "AnalyzedModuleArgs":
    from unsible.modules import get_module_info
    from unsible.partial_evaluation import analyze_structure
    from unsible.task_types import parse_module_string_args

    if module_args is None:
        return _empty_module_args()
    if isinstance(module_args, str):
        module_args = parse_module_string_args(module, module_args)

    info = get_module_info(module)
    condition_fields = info.condition_fields if info and info.condition_fields else set()
    condition_paths = _compute_condition_paths(module_args, condition_fields)

    return analyze_structure(module_args, condition_paths=condition_paths)


def _extract_base_fields(raw: RawTask) -> dict[str, Any]:
    from unsible.partial_evaluation import AnalyzedValue, analyze_loop

    task_dict = raw.task_dict
    loop, loop_var = _normalize_loop(task_dict)

    first_found = None
    if "with_first_found" in task_dict:
        raw_candidates = task_dict["with_first_found"]
        first_found = [AnalyzedValue.from_string(c) if isinstance(c, str) else c for c in raw_candidates]

    fileglob = None
    if "with_fileglob" in task_dict:
        raw_glob = task_dict["with_fileglob"]
        if isinstance(raw_glob, list):
            raw_glob = raw_glob[0]
        fileglob = AnalyzedValue.from_string(raw_glob) if isinstance(raw_glob, str) else raw_glob

    notify_raw = task_dict.get("notify")
    notify: list[AnalyzedValue] = []
    if notify_raw:
        raw_strings: list[str]
        if isinstance(notify_raw, str):
            raw_strings = [notify_raw]
        elif isinstance(notify_raw, list):
            raw_strings = [n for n in notify_raw if isinstance(n, str)]
        else:
            raw_strings = []
        notify = [AnalyzedValue.from_string(n) for n in raw_strings]

    failed_when = _analyze_optional_condition(task_dict.get("failed_when"))
    changed_when = _analyze_optional_condition(task_dict.get("changed_when"))
    until_cond = _analyze_optional_condition(task_dict.get("until"))

    return {
        "source_file": raw.source_file,
        "role": raw.role,
        "name": task_dict.get("name"),
        "when": _analyze_when(task_dict.get("when", True)),
        "register": task_dict.get("register"),
        "vars": _analyze_vars(task_dict.get("vars", {})),
        "loop": analyze_loop(loop),
        "loop_var": loop_var,
        "first_found": first_found,
        "fileglob": fileglob,
        "check_mode": task_dict.get("check_mode"),
        "notify": notify,
        "failed_when": failed_when,
        "changed_when": changed_when,
        "until": until_cond,
        "_raw_dict": task_dict,
    }


def parse_task_def(raw: RawTask) -> TaskDef:
    task_dict = raw.task_dict
    base = _extract_base_fields(raw)
    modules = extract_module(task_dict)

    if len(modules) == 0:
        raise ValueError(f"Could not determine module type from task: {task_dict}")
    if len(modules) > 1:
        names = ", ".join(m[0] for m in modules)
        raise ValueError(f"Task has multiple modules: {names}: {raw}")

    module, module_key = modules[0]

    if module == "block":
        loop_keys = {"loop", "with_items", "with_list", "with_dict", "with_first_found", "with_fileglob"}
        found_loop_keys = loop_keys & set(task_dict.keys())
        if found_loop_keys:
            key = next(iter(found_loop_keys))
            raise ValueError(f"'{key}' is not a valid attribute for a Block")

        raw_block_tasks = task_dict.get("block", [])
        parsed_block_tasks = [parse_task_def(RawTask(t, raw.source_file, raw.role)) for t in raw_block_tasks]
        return BlockTaskDef(
            **base,
            block_tasks=parsed_block_tasks,
        )

    if module in ("include", "include_tasks", "import_tasks"):
        args = task_dict.get(module_key, {})
        if isinstance(args, str):
            file_path = args
        elif isinstance(args, dict):
            file_path = args.get("file", "")
        else:
            file_path = ""

        if "{{" in file_path:
            return DynamicIncludeTasksDef(
                **base,
                file=file_path,
                is_import=(module == "import_tasks"),
            )

        return IncludeTasksDef(
            **base,
            file=file_path,
            is_import=(module == "import_tasks"),
        )

    if module == "include_role":
        args = task_dict.get(module_key, {})
        return IncludeRoleDef(
            **base,
            role_name=args.get("name", ""),
            tasks_from=args.get("tasks_from"),
        )

    if module == "include_vars":
        args = task_dict.get(module_key, {})
        vars_file: str | None
        if isinstance(args, str):
            vars_file = args
        elif isinstance(args, dict):
            vars_file = args.get("file")
        else:
            vars_file = None

        return IncludeVarsDef(
            **base,
            file=vars_file,
        )

    if module == "template":
        from unsible.partial_evaluation import AnalyzedValue as AV
        from unsible.task_types import parse_module_string_args

        raw_args = task_dict.get(module_key, {})
        if isinstance(raw_args, MarkedStr):
            raw_args = parse_module_string_args("template", raw_args)
        raw_args = raw_args or MarkedDict({}, None, None, ())

        src = raw_args.get("src", "")
        remaining = MarkedDict({k: v for k, v in raw_args.items() if k != "src"}, raw_args.mark, raw_args.end_mark, ())

        source: StaticTemplateSource | DynamicTemplateSource
        if isinstance(src, str) and "{{" not in src:
            source = StaticTemplateSource(src=src)
        else:
            source = DynamicTemplateSource(src_template=AV.from_string(src))

        return TemplateTaskDef(
            **base,
            source=source,
            module_key=module_key,
            module_args=_analyze_module_args(remaining, module),
        )

    raw_module_args = task_dict.get(module_key, {})
    if raw_module_args is None:
        # some modules like service_facts or postgresql ping
        # may take `null` as argument
        module_args: MarkedDict | MarkedStr = MarkedDict({}, None, None, ())
    else:
        module_args = raw_module_args

    return ModuleTaskDef(
        **base,
        module=module,
        module_key=module_key,
        module_args=_analyze_module_args(module_args, module),
    )


def parse_handler_def(raw: RawTask) -> HandlerTaskDef:
    handler_dict = raw.task_dict

    name = handler_dict.get("name")
    if not name:
        raise ValueError(f"Handler must have a name: {handler_dict}")

    modules = extract_module(handler_dict)
    if len(modules) == 0:
        raise ValueError(f"Could not determine module type from handler: {handler_dict}")
    if len(modules) > 1:
        names = ", ".join(m[0] for m in modules)
        raise ValueError(f"Handler has multiple modules: {names}")

    module, module_key = modules[0]

    listen_raw = handler_dict.get("listen")
    if isinstance(listen_raw, str):
        listen: list[str] = [listen_raw]
    elif isinstance(listen_raw, list):
        listen = [s for s in listen_raw if isinstance(s, str)]
    else:
        listen = []

    from unsible.partial_evaluation import AnalyzedValue, analyze_loop

    loop, loop_var = _normalize_loop(handler_dict)

    raw_module_args = handler_dict.get(module_key, {})
    if raw_module_args is None:
        module_args: MarkedDict | MarkedStr = MarkedDict({}, None, None, ())
    else:
        module_args = raw_module_args

    notify_raw = handler_dict.get("notify")
    notify: list[AnalyzedValue] = []
    if notify_raw:
        if isinstance(notify_raw, str):
            raw_strings = [notify_raw]
        elif isinstance(notify_raw, list):
            raw_strings = [n for n in notify_raw if isinstance(n, str)]
        else:
            raw_strings = []
        notify = [AnalyzedValue.from_string(n) for n in raw_strings]

    return HandlerTaskDef(
        name=name,
        module=module,
        module_key=module_key,
        module_args=_analyze_module_args(module_args, module),
        listen=listen,
        notify=notify,
        loop=analyze_loop(loop),
        loop_var=loop_var,
        when=_analyze_when(handler_dict.get("when", True)),
        source_file=raw.source_file,
        role=raw.role,
        _raw_dict=handler_dict,
    )


def parse_handlers(handler_dicts: list[MarkedDict], source_file: str, role: str | None = None) -> list[HandlerTaskDef]:
    return [parse_handler_def(RawTask(hd, source_file, role)) for hd in handler_dicts]


def parse_raw_handlers(raw_tasks: list[RawTask]) -> list[HandlerTaskDef]:
    return [parse_handler_def(raw) for raw in raw_tasks]


def _matches_type(value: Any, hint: Any) -> bool:
    if hint is Any:
        return True

    origin = get_origin(hint)

    if origin is Union:
        return any(_matches_type(value, arg) for arg in get_args(hint))

    if origin is list:
        if not isinstance(value, list):
            return False
        args = get_args(hint)
        if not args:
            return True
        return all(_matches_type(item, args[0]) for item in value)

    if origin is dict:
        if not isinstance(value, dict):
            return False
        args = get_args(hint)
        if not args:
            return True
        k_type, v_type = args
        return all(_matches_type(k, k_type) and _matches_type(v, v_type) for k, v in value.items())

    if isinstance(hint, type):
        return isinstance(value, hint)

    return True


def validate_module_args(module: str, analyzed: "AnalyzedModuleArgs") -> "list[tuple[str, Rule]]":
    from unsible import builtin_rules
    from unsible.modules import get_module_info

    info = get_module_info(module)
    if not info:
        return [(f"Can't type-check unknown module '{module}'", builtin_rules.NOT_IMPLEMENTED)]

    hints = get_type_hints(info.args_type)
    warnings: list[tuple[str, Rule]] = []
    for key, value in analyzed.raw.items():
        if not isinstance(key, str):
            continue
        if key not in hints:
            warnings.append((f"Unknown parameter '{key}' for module '{module}'", builtin_rules.UNKNOWN_PARAMETER))
            continue
        leaf = analyzed.leaves.get((key,))
        if leaf is not None and leaf.analysis.has_templates:
            continue
        if not _matches_type(value, hints[key]):
            warnings.append(
                (
                    f"'{module}.{key}' expects {hints[key]}, got {type(value).__name__}: {value!r}",
                    builtin_rules.INVALID_TASK,
                )
            )
    return warnings
