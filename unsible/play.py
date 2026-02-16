import functools
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from unsible.ansible_config import find_ansible_cfg, parse_ansible_cfg
from unsible.inventory import HashBehaviour, _merge_vars
from unsible.marked_yaml import (
    MarkedDict,
    MarkedStr,
    load_yaml_file,
    load_yaml_file_all,
    load_yaml_vars_file,
)
from unsible.task_def import RawTask

RoleDependency = tuple[str, str | list | None, dict]


@functools.cache
def load_role_meta(role_name: str, playbook_dir: str = ".") -> dict:
    role_base = find_role_base(playbook_dir)
    if not role_base:
        return {}
    for ext in ("yml", "yaml"):
        meta_path = os.path.join(role_base, role_name, "meta", f"main.{ext}")
        if os.path.exists(meta_path):
            return load_yaml_file(meta_path) or {}
    return {}


def resolve_role_dependencies(
    role_list: list,
    playbook_dir: str,
    ancestors: set[str] | None = None,
) -> list[RoleDependency]:
    if ancestors is None:
        ancestors = set()

    result: list[RoleDependency] = []
    seen: set[str] = set()

    for role_entry in role_list:
        role_name: str
        if isinstance(role_entry, str):
            role_name = role_entry
            when_cond = None
            metadata: dict = {}
        elif isinstance(role_entry, dict):
            name_or_none = role_entry.get("name") or role_entry.get("role")
            if not name_or_none:
                raise ValueError(f"Role entry must have 'name' or 'role' key: {role_entry}")
            _ROLE_DIRECTIVE_KEYS = {"name", "role", "when", "tags", "become", "become_user", "vars"}
            role_name = name_or_none
            when_cond = role_entry.get("when")
            role_vars = {k: v for k, v in role_entry.items() if k not in _ROLE_DIRECTIVE_KEYS}
            metadata = {k: v for k, v in role_entry.items() if k in _ROLE_DIRECTIVE_KEYS - {"name", "role", "when"}}
            if role_vars:
                existing_vars = metadata.get("vars", {})
                metadata[MarkedStr("vars", None, None)] = MarkedDict({**existing_vars, **role_vars}, None, None, ())
        else:
            raise ValueError(f"Invalid role entry: {role_entry}")

        if role_name in ancestors:
            cycle_path = " -> ".join(list(ancestors) + [role_name])
            raise ValueError(f"Circular role dependency detected: {cycle_path}")

        if role_name in seen:
            continue

        meta = load_role_meta(role_name, playbook_dir)
        dependencies = meta.get("dependencies", [])

        if dependencies:
            new_ancestors = ancestors | {role_name}
            dep_resolved = resolve_role_dependencies(dependencies, playbook_dir, new_ancestors)
            for dep_name, dep_when, dep_meta in dep_resolved:
                if dep_name not in seen:
                    result.append((dep_name, dep_when, dep_meta))
                    seen.add(dep_name)

        result.append((role_name, when_cond, metadata))
        seen.add(role_name)

    return result


@dataclass(frozen=True, slots=True)
class ImportEntry:
    source_file: str
    line: int | None
    name: str | None


@dataclass(frozen=True, slots=True)
class Play:
    name: str | None
    hosts: list[str]
    tasks: list[RawTask]
    handlers: list[RawTask]
    vars: dict
    roles: list[str] = field(default_factory=list)
    role_defaults: dict = field(default_factory=dict)
    vars_over_defaults: dict = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    serial: int | None = None
    import_context: tuple[ImportEntry, ...] = ()

    @staticmethod
    def from_dict(play_dict: dict, playbook_dir: str, playbook_filename: str) -> "Play":
        name = play_dict.get("name")

        host_pattern = play_dict.get("hosts", [])
        if isinstance(host_pattern, str):
            hosts = [host_pattern]
        elif isinstance(host_pattern, list):
            hosts = host_pattern
        else:
            hosts = []

        cfg_path = find_ansible_cfg(playbook_dir)
        hash_behaviour = HashBehaviour.REPLACE
        if cfg_path:
            cfg = parse_ansible_cfg(cfg_path)
            if "hash_behaviour" in cfg and cfg["hash_behaviour"] == "merge":
                hash_behaviour = HashBehaviour.MERGE

        role_defaults_merged: dict[str, Any] = {}
        vars_over_defaults: dict[str, Any] = {}
        resolved_roles = []

        if "roles" in play_dict:
            role_list = play_dict["roles"]
            if isinstance(role_list, str):
                role_list = [role_list]
            resolved_roles = resolve_role_dependencies(role_list, playbook_dir)

            for role_name, when_cond, metadata in resolved_roles:
                rd = load_role_defaults(role_name, playbook_dir, hash_behaviour)
                role_defaults_merged = _merge_vars(role_defaults_merged, rd, hash_behaviour)

        if "vars_files" in play_dict:
            vars_files = play_dict["vars_files"]
            if isinstance(vars_files, str):
                vars_files = [vars_files]

            for vars_file in vars_files:
                vars_file_path = os.path.join(playbook_dir, vars_file)
                if os.path.exists(vars_file_path):
                    vars_data = load_yaml_vars_file(vars_file_path)
                    if vars_data:
                        vars_over_defaults = _merge_vars(vars_over_defaults, vars_data, hash_behaviour)

        for role_name, when_cond, metadata in resolved_roles:
            role_vars = load_role_vars(role_name, playbook_dir)
            vars_over_defaults = _merge_vars(vars_over_defaults, role_vars, hash_behaviour)

        if "vars" in play_dict:
            vars_over_defaults = _merge_vars(vars_over_defaults, play_dict["vars"], hash_behaviour)

        play_vars = _merge_vars(role_defaults_merged, vars_over_defaults, hash_behaviour)

        tags = play_dict.get("tags", [])
        if isinstance(tags, str):
            tags = [tags]
        serial = play_dict.get("serial")

        play_tasks = []

        role_marks: dict[str, tuple] = {}
        if "roles" in play_dict:
            for entry in play_dict["roles"]:
                if isinstance(entry, MarkedStr):
                    role_marks[str(entry)] = (entry.mark, entry.end_mark)
                elif isinstance(entry, MarkedDict):
                    name = entry.get("name") or entry.get("role")
                    if name and entry.mark:
                        role_marks[str(name)] = (entry.mark, entry.end_mark)

        for role_name, when_cond, metadata in resolved_roles:
            mark, end_mark = role_marks.get(role_name, (None, None))
            include_role_task: MarkedDict = MarkedDict(
                {
                    MarkedStr("include_role", None, None): MarkedDict(
                        {MarkedStr("name", None, None): role_name}, None, None, ()
                    ),
                },
                mark,
                end_mark,
                (),
            )
            if when_cond:
                include_role_task[MarkedStr("when", None, None)] = when_cond
            if metadata:
                include_role_task.update(metadata)

            play_tasks.append(RawTask(include_role_task, playbook_filename, role_name))

        if "tasks" in play_dict:
            tasks = play_dict["tasks"]
            play_tasks.extend(RawTask(t, playbook_filename) for t in tasks)

        play_handlers: list[RawTask] = []
        if "handlers" in play_dict:
            raw_handlers = play_dict["handlers"]
            play_handlers.extend(RawTask(h, playbook_filename) for h in raw_handlers)

        role_names = [r[0] for r in resolved_roles]

        return Play(
            name=name,
            hosts=hosts,
            tasks=play_tasks,
            handlers=play_handlers,
            vars=play_vars,
            roles=role_names,
            role_defaults=role_defaults_merged,
            vars_over_defaults=vars_over_defaults,
            tags=tags,
            serial=serial,
        )


@functools.cache
def find_role_base(playbook_dir: str) -> Path | None:
    current = os.path.abspath(playbook_dir)
    while current != os.path.dirname(current):
        roles_path = os.path.join(current, "roles")
        if os.path.isdir(roles_path):
            return Path(roles_path)
        current = os.path.dirname(current)
    if os.path.isdir("roles"):
        return Path("roles")
    return None


@functools.cache
def load_role_defaults(
    role_name: str, playbook_dir: str = ".", hash_behaviour: HashBehaviour = HashBehaviour.REPLACE
) -> dict:
    role_base = find_role_base(playbook_dir)
    if not role_base:
        return {}

    main_dir = os.path.join(role_base, role_name, "defaults", "main")
    if os.path.isdir(main_dir):
        merged: dict = {}
        for entry in sorted(os.listdir(main_dir)):
            if not entry.endswith((".yml", ".yaml")):
                continue
            var_data = load_yaml_vars_file(os.path.join(main_dir, entry))
            if var_data:
                merged = _merge_vars(merged, var_data, hash_behaviour)
        return merged

    for ext in "yml", "yaml":
        defaults_path = os.path.join(role_base, role_name, "defaults", f"main.{ext}")
        if os.path.exists(defaults_path):
            var_data = load_yaml_vars_file(defaults_path)
            return var_data if var_data else {}

    return {}


def load_role_group_defaults(
    role_name: str, playbook_dir: str, group_names: list[str], hash_behaviour: HashBehaviour
) -> dict:
    existing = _load_role_group_defaults_index(role_name, playbook_dir)
    if not existing:
        return {}

    merged: dict = {}
    for group_name in group_names:
        path = existing.get(group_name)
        if path:
            data = load_yaml_vars_file(path)
            if data:
                merged = _merge_vars(merged, data, hash_behaviour)

    return merged


@functools.cache
def _load_role_group_defaults_index(role_name: str, playbook_dir: str) -> dict[str, Path]:
    role_base = find_role_base(playbook_dir)
    if not role_base:
        return {}

    defaults_path = Path(role_base, role_name, "defaults")
    if not defaults_path.is_dir():
        return {}

    existing: dict[str, Path] = {}
    for p in defaults_path.glob("*.yml"):
        existing[p.stem] = p
    for p in defaults_path.glob("*.yaml"):
        existing.setdefault(p.stem, p)
    return existing


@functools.cache
def load_role_vars(role_name: str, playbook_dir: str = ".") -> dict:
    role_base = find_role_base(playbook_dir)
    if not role_base:
        return {}

    for ext in "yml", "yaml":
        vars_path = os.path.join(role_base, role_name, "vars", f"main.{ext}")
        if os.path.exists(vars_path):
            var_data = load_yaml_vars_file(vars_path)
            return var_data if var_data else {}

    return {}


def parse_playbook(pb_path: str, _seen: frozenset[str] | None = None) -> list[Play]:
    abs_path = os.path.abspath(pb_path)
    if _seen is None:
        _seen = frozenset()
    if abs_path in _seen:
        raise ValueError(f"Circular import_playbook detected: {abs_path}")
    _seen = _seen | {abs_path}

    playbook_dir = os.path.dirname(abs_path)
    playbook_filename = abs_path

    plays_list = []

    playbooks = load_yaml_file_all(pb_path)

    for doc in playbooks:
        if isinstance(doc, list):
            play_dicts = doc
        else:
            play_dicts = [doc]

        for play_dict in play_dicts:
            imported_path = play_dict.get("import_playbook") or play_dict.get("ansible.builtin.import_playbook")
            if imported_path is not None:
                resolved = os.path.join(playbook_dir, str(imported_path))
                if not os.path.exists(resolved):
                    raise FileNotFoundError(f"Imported playbook not found: {resolved}")
                import_vars = play_dict.get("vars", {})
                imported_plays = parse_playbook(resolved, _seen)
                entry = ImportEntry(
                    source_file=playbook_filename,
                    line=play_dict.mark.line if play_dict.mark else None,
                    name=play_dict.get("name"),
                )
                if import_vars:
                    cfg_path = find_ansible_cfg(playbook_dir)
                    hb = HashBehaviour.REPLACE
                    if cfg_path:
                        cfg = parse_ansible_cfg(cfg_path)
                        if cfg.get("hash_behaviour") == "merge":
                            hb = HashBehaviour.MERGE
                    for play in imported_plays:
                        plays_list.append(
                            replace(
                                play,
                                vars=_merge_vars(play.vars, import_vars, hb),
                                vars_over_defaults=_merge_vars(play.vars_over_defaults, import_vars, hb),
                                import_context=(entry,) + play.import_context,
                            )
                        )
                else:
                    for play in imported_plays:
                        plays_list.append(replace(play, import_context=(entry,) + play.import_context))
                continue

            play = Play.from_dict(play_dict, playbook_dir, playbook_filename)
            plays_list.append(play)

    return plays_list
