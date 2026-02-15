import functools
import json
import shlex
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any

from unsible.lib import _deep_merge_dicts
from unsible.marked_yaml import load_yaml_vars_file


class HashBehaviour(Enum):
    REPLACE = "replace"
    MERGE = "merge"


def _merge_vars(base: dict[str, Any], other: dict[str, Any], hash_behaviour: HashBehaviour) -> dict[str, Any]:
    if hash_behaviour is HashBehaviour.MERGE:
        return _deep_merge_dicts(base, other)
    result = base.copy()
    result.update(other)
    return result


@dataclass(frozen=True, slots=True)
class Inventory:
    hosts: set[str] = field(default_factory=set)
    host_vars: dict[str, dict[str, Any]] = field(default_factory=dict)
    groups: dict[str, list[str]] = field(default_factory=dict)
    group_vars: dict[str, dict[str, Any]] = field(default_factory=dict)
    group_children: dict[str, list[str]] = field(default_factory=dict)
    inventory_dir: str = ""
    hash_behaviour: HashBehaviour = HashBehaviour.REPLACE

    def __hash__(self) -> int:
        return id(self)


def parse_inventory(content: str) -> Inventory:
    inventory = Inventory()
    inventory.groups["all"] = []

    lines = content.splitlines()

    current_group = None
    current_section_type = None

    for line in lines:
        line = line.strip()

        if not line or line.startswith("#"):
            continue

        line = line.split("#")[0].strip()

        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]

            if ":vars" in section:
                group_name = section.replace(":vars", "")
                current_group = group_name
                current_section_type = "vars"
                if group_name not in inventory.group_vars:
                    inventory.group_vars[group_name] = {}
            elif ":children" in section:
                group_name = section.replace(":children", "")
                current_group = group_name
                current_section_type = "children"
                if group_name not in inventory.groups:
                    inventory.groups[group_name] = []
            else:
                current_group = section
                current_section_type = "hosts"
                if current_group not in inventory.groups:
                    inventory.groups[current_group] = []
        else:
            if current_section_type == "vars":
                assert current_group is not None
                key, value = _parse_var_line(line)
                inventory.group_vars[current_group][key] = value
            elif current_section_type == "children":
                assert current_group is not None
                child_group = line.strip()
                if current_group not in inventory.group_children:
                    inventory.group_children[current_group] = []
                if child_group not in inventory.group_children[current_group]:
                    inventory.group_children[current_group].append(child_group)
            else:
                host, vars_dict = _parse_host_line(line)
                inventory.hosts.add(host)
                inventory.groups["all"].append(host)

                if vars_dict:
                    if host not in inventory.host_vars:
                        inventory.host_vars[host] = {}
                    inventory.host_vars[host].update(vars_dict)

                if current_group:
                    inventory.groups[current_group].append(host)

    _resolve_group_children(inventory)
    return inventory


def _parse_host_line(line: str) -> tuple[str, dict[str, str]]:
    parts = shlex.split(line)
    host = parts[0]
    vars_dict = {}

    for part in parts[1:]:
        if "=" in part:
            key, value = part.split("=", 1)
            # Try to parse as JSON for lists, dicts, booleans, numbers
            try:
                parsed_value = json.loads(value)
                vars_dict[key] = parsed_value
            except (json.JSONDecodeError, ValueError):
                vars_dict[key] = value

    return host, vars_dict


def _parse_var_line(line: str) -> tuple[str, str]:
    key, value = line.split("=", 1)
    value = value.strip()

    # Try to parse as JSON for lists, dicts, booleans, numbers
    try:
        parsed_value = json.loads(value)
        return key.strip(), parsed_value
    except (json.JSONDecodeError, ValueError):
        return key.strip(), value


def parse_yaml_inventory(data: dict[str, Any]) -> Inventory:
    inventory = Inventory()
    inventory.groups["all"] = []

    def process_group(group_name: str, group_data: dict[str, Any]):
        if group_name not in inventory.groups:
            inventory.groups[group_name] = []

        if "hosts" in group_data and isinstance(group_data["hosts"], dict):
            for host_name, host_data in group_data["hosts"].items():
                inventory.hosts.add(host_name)
                if host_name not in inventory.groups["all"]:
                    inventory.groups["all"].append(host_name)
                if host_name not in inventory.groups[group_name]:
                    inventory.groups[group_name].append(host_name)

                if host_data and isinstance(host_data, dict):
                    if host_name not in inventory.host_vars:
                        inventory.host_vars[host_name] = {}
                    inventory.host_vars[host_name].update(host_data)

        if "vars" in group_data and isinstance(group_data["vars"], dict):
            if group_name not in inventory.group_vars:
                inventory.group_vars[group_name] = {}
            inventory.group_vars[group_name].update(group_data["vars"])

        if "children" in group_data and isinstance(group_data["children"], dict):
            for child_name, child_data in group_data["children"].items():
                process_group(child_name, child_data or {})
                if group_name not in inventory.group_children:
                    inventory.group_children[group_name] = []
                if child_name not in inventory.group_children[group_name]:
                    inventory.group_children[group_name].append(child_name)

    if isinstance(data, dict):
        for group_name, group_data in data.items():
            if group_data is None:
                group_data = {}
            process_group(group_name, group_data)

    _resolve_group_children(inventory)
    return inventory


def _merge_inventories(base: Inventory, new: Inventory) -> Inventory:
    hb = base.hash_behaviour
    base.hosts.update(new.hosts)

    for group, hosts in new.groups.items():
        if group not in base.groups:
            base.groups[group] = []
        for host in hosts:
            if host not in base.groups[group]:
                base.groups[group].append(host)

    for host, vars_dict in new.host_vars.items():
        if host not in base.host_vars:
            base.host_vars[host] = {}
        base.host_vars[host] = _merge_vars(base.host_vars[host], vars_dict, hb)

    for group, vars_dict in new.group_vars.items():
        if group not in base.group_vars:
            base.group_vars[group] = {}
        base.group_vars[group] = _merge_vars(base.group_vars[group], vars_dict, hb)

    for group, children in new.group_children.items():
        if group not in base.group_children:
            base.group_children[group] = []
        for child in children:
            if child not in base.group_children[group]:
                base.group_children[group].append(child)

    return base


def _resolve_group_children(inventory: Inventory) -> None:
    def get_all_hosts_recursive(group_name: str, visited: set[str]) -> list[str]:
        if group_name in visited:
            return []
        visited.add(group_name)

        hosts = list(inventory.groups.get(group_name, []))

        for child in inventory.group_children.get(group_name, []):
            for host in get_all_hosts_recursive(child, visited):
                if host not in hosts:
                    hosts.append(host)

        return hosts

    for parent_group in inventory.group_children:
        if parent_group not in inventory.groups:
            inventory.groups[parent_group] = []

        all_hosts = get_all_hosts_recursive(parent_group, set())
        for host in all_hosts:
            if host not in inventory.groups[parent_group]:
                inventory.groups[parent_group].append(host)


def _load_vars_from_yaml(path: Path) -> dict[str, Any]:
    data = load_yaml_vars_file(path)
    return data if isinstance(data, dict) else {}


@functools.cache
def _vars_dir_index(vars_dir: Path) -> tuple[dict[str, list[Path]], set[str]]:
    if not vars_dir.exists():
        return {}, set()
    files: dict[str, list[Path]] = {}
    subdirs: set[str] = set()
    for p in vars_dir.glob("*.yml"):
        files.setdefault(p.stem, []).append(p)
    for p in vars_dir.glob("*.yaml"):
        files.setdefault(p.stem, []).append(p)
    for p in vars_dir.iterdir():
        if p.is_dir():
            subdirs.add(p.name)
    return files, subdirs


@functools.cache
def load_host_vars(
    inventory_dir: Path, hostname: str, hash_behaviour: HashBehaviour = HashBehaviour.REPLACE
) -> dict[str, Any]:
    host_vars_dir = inventory_dir / "host_vars"
    file_index, subdirs = _vars_dir_index(host_vars_dir)

    vars_dict: dict[str, Any] = {}
    for path in file_index.get(hostname, []):
        vars_dict = _merge_vars(vars_dict, _load_vars_from_yaml(path), hash_behaviour)

    if hostname in subdirs:
        host_dir = host_vars_dir / hostname
        for vars_file in sorted(host_dir.glob("*.yml")) + sorted(host_dir.glob("*.yaml")):
            vars_dict = _merge_vars(vars_dict, _load_vars_from_yaml(vars_file), hash_behaviour)

    return vars_dict


@functools.cache
def load_group_vars(
    inventory_dir: Path, group_name: str, hash_behaviour: HashBehaviour = HashBehaviour.REPLACE
) -> dict[str, Any]:
    group_vars_dir = inventory_dir / "group_vars"
    file_index, subdirs = _vars_dir_index(group_vars_dir)

    vars_dict: dict[str, Any] = {}
    for path in file_index.get(group_name, []):
        vars_dict = _merge_vars(vars_dict, _load_vars_from_yaml(path), hash_behaviour)

    if group_name in subdirs:
        group_dir = group_vars_dir / group_name
        for vars_file in sorted(group_dir.glob("*.yml")) + sorted(group_dir.glob("*.yaml")):
            vars_dict = _merge_vars(vars_dict, _load_vars_from_yaml(vars_file), hash_behaviour)

    return vars_dict


def parse_inventory_structure(path: str, hash_behaviour: HashBehaviour = HashBehaviour.REPLACE) -> Inventory:
    file_path = Path(path)

    if file_path.is_dir():
        return _parse_inventory_dir_structure(path, hash_behaviour)

    content = file_path.read_text()
    if path.endswith((".yml", ".yaml", ".json")):
        data = load_yaml_vars_file(file_path)
        inventory = parse_yaml_inventory(data)
    else:
        inventory = parse_inventory(content)

    inventory = replace(inventory, hash_behaviour=hash_behaviour)
    _resolve_group_children(inventory)
    return inventory


def _parse_inventory_dir_structure(directory: str, hash_behaviour: HashBehaviour = HashBehaviour.REPLACE) -> Inventory:
    dir_path = Path(directory)
    inventory = Inventory(hash_behaviour=hash_behaviour)
    inventory.groups["all"] = []

    inventory_files = []
    for item in dir_path.iterdir():
        if not item.is_file():
            continue
        if item.name.startswith("."):
            continue
        inventory_files.append(item)

    inventory_files.sort()

    for inv_file in inventory_files:
        content = inv_file.read_text()
        if inv_file.suffix in [".yml", ".yaml", ".json"]:
            data = load_yaml_vars_file(inv_file)
            file_inventory = parse_yaml_inventory(data)
        else:
            file_inventory = parse_inventory(content)

        inventory = _merge_inventories(inventory, file_inventory)

    _resolve_group_children(inventory)

    return inventory


def load_inventory_with_limit(
    path: str, limit: str | None = None, hash_behaviour: HashBehaviour = HashBehaviour.REPLACE
) -> Inventory:
    inventory = parse_inventory_structure(path, hash_behaviour)
    inventory_dir = Path(path) if Path(path).is_dir() else Path(path).parent
    inventory = replace(inventory, inventory_dir=str(inventory_dir.resolve()))

    hosts_to_load = set(inventory.hosts)
    groups_to_load = set(inventory.groups.keys())

    if limit:
        limit_items = [item.strip() for item in limit.split(",")]

        includes: list[str] = []
        excludes: list[str] = []
        for item in limit_items:
            if item.startswith("!"):
                excludes.append(item[1:])
            else:
                includes.append(item)

        limited_hosts: set[str] = set()
        for item in includes:
            if item == "all":
                limited_hosts.update(inventory.hosts)
            elif item in inventory.hosts:
                limited_hosts.add(item)
            elif item in inventory.groups:
                limited_hosts.update(inventory.groups[item])

        for item in excludes:
            if item in inventory.hosts:
                limited_hosts.discard(item)
            elif item in inventory.groups:
                limited_hosts -= set(inventory.groups[item])

        hosts_to_load &= limited_hosts

        limited_groups = set()
        for host in hosts_to_load:
            for group_name, group_hosts in inventory.groups.items():
                if host in group_hosts:
                    limited_groups.add(group_name)

        groups_to_load &= limited_groups

    hb = inventory.hash_behaviour
    for group in groups_to_load:
        group_vars = load_group_vars(inventory_dir, group, hb)
        if group not in inventory.group_vars:
            inventory.group_vars[group] = {}
        inventory.group_vars[group] = _merge_vars(inventory.group_vars[group], group_vars, hb)

    for host in hosts_to_load:
        host_vars = load_host_vars(inventory_dir, host, hb)
        if host not in inventory.host_vars:
            inventory.host_vars[host] = {}
        inventory.host_vars[host] = _merge_vars(inventory.host_vars[host], host_vars, hb)

    if limit:
        inventory = replace(inventory, hosts=hosts_to_load)

    return inventory


@functools.cache
def get_host_groups(inventory: Inventory, hostname: str) -> list[str]:
    groups = [name for name, hosts in inventory.groups.items() if hostname in hosts]
    return groups


def match_single_pattern(pattern: str, inventory: Inventory) -> set[str]:
    pattern = pattern.strip()

    if pattern == "all":
        return set(inventory.hosts)

    matched = set()

    if pattern in inventory.hosts:
        matched.add(pattern)

    if pattern in inventory.groups:
        matched.update(inventory.groups[pattern])

    return matched


def match_host_pattern(pattern: str | list[str], inventory: Inventory) -> set[str]:
    if isinstance(pattern, list):
        matched = set()
        for p in pattern:
            matched.update(match_host_pattern(p, inventory))
        return matched

    included = set()
    excluded = set()

    for segment in pattern.split(","):
        segment = segment.strip()
        if segment.startswith("!"):
            excluded.update(match_single_pattern(segment[1:], inventory))
        else:
            included.update(match_single_pattern(segment, inventory))

    return included - excluded


def get_merged_host_vars(
    inventory: Inventory,
    hostname: str,
    role_defaults: dict[str, Any] | None = None,
    play_vars: dict[str, Any] | None = None,
    playbook_dir: str | None = None,
) -> dict[str, Any]:
    hb = inventory.hash_behaviour
    merged_vars: dict[str, Any] = {}

    if role_defaults:
        merged_vars = _merge_vars(merged_vars, role_defaults, hb)

    if "all" in inventory.group_vars:
        merged_vars = _merge_vars(merged_vars, inventory.group_vars["all"], hb)

    host_groups = get_host_groups(inventory, hostname)
    for group in host_groups:
        if group != "all" and group in inventory.group_vars:
            merged_vars = _merge_vars(merged_vars, inventory.group_vars[group], hb)

    if playbook_dir:
        playbook_path = Path(playbook_dir)
        playbook_all_vars = load_group_vars(playbook_path, "all", hb)
        if playbook_all_vars:
            merged_vars = _merge_vars(merged_vars, playbook_all_vars, hb)

        for group in host_groups:
            if group != "all":
                playbook_group_vars = load_group_vars(playbook_path, group, hb)
                if playbook_group_vars:
                    merged_vars = _merge_vars(merged_vars, playbook_group_vars, hb)

    if play_vars:
        merged_vars = _merge_vars(merged_vars, play_vars, hb)

    if hostname in inventory.host_vars:
        merged_vars = _merge_vars(merged_vars, inventory.host_vars[hostname], hb)

    if playbook_dir:
        playbook_host_vars = load_host_vars(Path(playbook_dir), hostname, hb)
        if playbook_host_vars:
            merged_vars = _merge_vars(merged_vars, playbook_host_vars, hb)

    merged_vars["group_names"] = [g for g in sorted(host_groups) if g != "all"]

    return merged_vars
