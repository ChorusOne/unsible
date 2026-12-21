import base64
import functools
import io
import ipaddress
import itertools
import json
import random
import re
import shlex
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, NotRequired, TypedDict

import jinja2.filters as jinja_filters
import jmespath
import yaml
from jinja2 import Environment, Undefined, UndefinedError
from packaging.version import Version as PEP440Version


class AnsibleUndefined(Undefined):
    def __getattr__(self, name):
        return self

    def __getitem__(self, key):
        return self

    def __str__(self):
        raise UndefinedError(f"Attempted to render undefined variable: {self._undefined_name!r}")


class AnsibleHostvarsProxy(Mapping[str, Any]):
    """Lazy proxy for Ansible's `hostvars` magic variable.
    Resolves a host's merged vars on first access and caches the result.
    Returns AnsibleUndefined for unknown hosts so that runtime-only
    hostnames (e.g. from register) don't crash static analysis."""

    __slots__ = ("_all_hosts", "_resolve", "_cache")

    def __init__(self, all_hosts: frozenset[str], resolve: Callable[[str], dict]):
        self._all_hosts = all_hosts
        self._resolve = resolve
        self._cache: dict[str, dict] = {}

    def __getitem__(self, hostname: str) -> Any:
        if not isinstance(hostname, str) or hostname not in self._all_hosts:
            return AnsibleUndefined(name=f"hostvars[{hostname!r}]")
        if hostname not in self._cache:
            self._cache[hostname] = self._resolve(hostname)
        return self._cache[hostname]

    def __contains__(self, hostname: object) -> bool:
        return hostname in self._all_hosts

    def __iter__(self) -> Iterator[str]:
        return iter(self._all_hosts)

    def __len__(self) -> int:
        return len(self._all_hosts)

    def __str__(self) -> str:
        return ""

    def __bool__(self) -> bool:
        return True


class UnsibleOmit:
    def __repr__(self):
        return "<omit>"


def ipaddr_filter(value, query=""):
    if value is None or value == "":
        return False if not query else ""

    if isinstance(value, list):
        results = [ipaddr_filter(item, query) for item in value]
        return [r for r in results if r and r is not False]

    try:
        if "/" in str(value):
            ip_obj = ipaddress.ip_interface(str(value))
        else:
            ip_obj = ipaddress.ip_address(str(value))
    except (ValueError, ipaddress.AddressValueError, ipaddress.NetmaskValueError):
        return False if not query else ""

    if not query or query == "bool":
        return str(value)

    if query == "address":
        if isinstance(ip_obj, ipaddress.IPv4Interface) or isinstance(ip_obj, ipaddress.IPv6Interface):
            return str(ip_obj.ip)
        return str(ip_obj)

    if query == "network":
        if isinstance(ip_obj, ipaddress.IPv4Interface) or isinstance(ip_obj, ipaddress.IPv6Interface):
            return str(ip_obj.network.network_address)
        return str(ip_obj)

    if query == "prefix":
        if isinstance(ip_obj, ipaddress.IPv4Interface) or isinstance(ip_obj, ipaddress.IPv6Interface):
            return ip_obj.network.prefixlen
        return ""

    if query == "netmask":
        if isinstance(ip_obj, ipaddress.IPv4Interface) or isinstance(ip_obj, ipaddress.IPv6Interface):
            return str(ip_obj.network.netmask)
        return ""

    if query == "host":
        if isinstance(ip_obj, ipaddress.IPv4Interface) or isinstance(ip_obj, ipaddress.IPv6Interface):
            return str(ip_obj)
        return str(ip_obj)

    if query == "subnet":
        if isinstance(ip_obj, ipaddress.IPv4Interface) or isinstance(ip_obj, ipaddress.IPv6Interface):
            return str(ip_obj.network)
        return str(ip_obj)

    if query in ("ipv4", "4"):
        if isinstance(ip_obj, (ipaddress.IPv4Address, ipaddress.IPv4Interface)):
            return str(value)
        return False

    if query in ("ipv6", "6"):
        if isinstance(ip_obj, (ipaddress.IPv6Address, ipaddress.IPv6Interface)):
            return str(value)
        return False

    return str(value)


def comment_filter(text, decoration="#"):
    lines = text.splitlines()
    return "\n".join(f"{decoration} {line}" for line in lines)


def combine_filter(base_dict, *dicts, recursive=False, list_merge="replace"):
    if not isinstance(base_dict, dict):
        return base_dict

    result = base_dict.copy()

    for d in dicts:
        if not isinstance(d, dict):
            continue

        if recursive:
            result = _deep_merge_dicts(result, d, list_merge)
        else:
            result.update(d)

    return result


def _deep_merge_dicts(base, other, list_merge="replace"):
    result = base.copy()
    for key, value in other.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge_dicts(result[key], value, list_merge)
        elif key in result and isinstance(result[key], list) and isinstance(value, list):
            if list_merge == "append":
                result[key] = result[key] + value
            elif list_merge == "prepend":
                result[key] = value + result[key]
            elif list_merge == "append_rp":
                result[key] = result[key] + [item for item in value if item not in result[key]]
            elif list_merge == "prepend_rp":
                result[key] = [item for item in value if item not in result[key]] + result[key]
            else:
                result[key] = value
        else:
            result[key] = value
    return result


def flatten_filter(value, levels=None):
    def flatten_recursive(lst, current_level, max_level):
        result = []
        for item in lst:
            if isinstance(item, list) and (max_level is None or current_level < max_level):
                result.extend(flatten_recursive(item, current_level + 1, max_level))
            else:
                result.append(item)
        return result

    if not hasattr(value, "__iter__"):
        return value
    res = flatten_recursive(value, 0, levels)
    return res


def ipv4_filter(value, query=""):
    result = ipaddr_filter(value, query="ipv4")
    if not result or result is False:
        return result

    if query and query != "bool":
        return ipaddr_filter(result, query=query)

    return result


def ipv6_filter(value, query=""):
    result = ipaddr_filter(value, query="ipv6")
    if not result or result is False:
        return result

    if query and query != "bool":
        return ipaddr_filter(result, query=query)

    return result


def extract_filter(indices, container, attribute=None):
    if not isinstance(indices, list):
        indices = [indices]

    results = []
    for index in indices:
        if isinstance(container, dict):
            value = container.get(index)
        elif isinstance(container, list):
            try:
                value = container[index] if isinstance(index, int) else None
            except (IndexError, TypeError):
                value = None
        else:
            value = None

        if attribute and value is not None:
            if isinstance(value, dict):
                value = value.get(attribute)
            else:
                value = getattr(value, attribute, None)

        results.append(value)

    return results


_LOOSE_VERSION_RE = re.compile(r"(\d+|[a-zA-Z]+)")
_STRICT_VERSION_RE = re.compile(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?([ab](\d+))?$")

_VERSION_OPS = {
    "<": lambda a, b: a < b,
    "lt": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "le": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    "gt": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "ge": lambda a, b: a >= b,
    "==": lambda a, b: a == b,
    "eq": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "ne": lambda a, b: a != b,
}


def _loose_version_key(v: str) -> list[int | str]:
    parts = _LOOSE_VERSION_RE.findall(v)
    return [int(p) if p.isdigit() else p for p in parts]


def _strict_version_key(v: str) -> tuple[tuple[int, ...], tuple[str, int]]:
    m = _STRICT_VERSION_RE.match(v)
    if not m:
        raise ValueError(f"Invalid strict version: {v!r}")
    nums = tuple(int(x) for x in m.group(1, 2, 3) if x is not None)
    if m.group(4):
        prerelease = (m.group(4)[0], int(m.group(5)))
    else:
        # sorts after any prerelease letter
        prerelease = ("z", 0)
    return (nums, prerelease)


def _version_test(value: str, version: str, operator: str = "==", version_type: str = "loose") -> bool:
    op_func = _VERSION_OPS.get(operator)
    if not op_func:
        raise ValueError(f"Unknown version operator: {operator}")

    v, ver = str(value), str(version)

    if version_type == "loose":
        return op_func(_loose_version_key(v), _loose_version_key(ver))
    elif version_type == "strict":
        return op_func(_strict_version_key(v), _strict_version_key(ver))
    elif version_type in ("semver", "semantic"):
        return op_func(_loose_version_key(v), _loose_version_key(ver))
    elif version_type == "pep440":
        return op_func(PEP440Version(v), PEP440Version(ver))
    else:
        raise ValueError(f"Unknown version_type: {version_type!r}")


def _changed_test(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False

    if "changed" in value:
        return bool(value["changed"])

    items = value.get("results")

    return isinstance(items, list) and any(isinstance(item, Mapping) and item.get("changed") for item in items)


def make_eager(filter_func):
    @functools.wraps(filter_func)
    def wrapper(*args, **kwargs):
        result = filter_func(*args, **kwargs)
        if hasattr(result, "__iter__") and not isinstance(result, (str, dict, list)):
            return list(result)
        return result

    return wrapper


def register_ansible_filters(env: Environment):
    env.filters["intersect"] = lambda a, b: [x for x in a if x in b]

    def unique(x):
        return list(dict.fromkeys(x))

    env.filters["unique"] = unique
    env.filters["flatten"] = flatten_filter
    env.filters["sort"] = sorted
    env.filters["b64decode"] = lambda x: base64.b64decode(x).decode("utf-8")
    env.filters["b64encode"] = lambda x: base64.b64encode(x.encode()).decode("ascii")
    env.filters["trim"] = lambda x: x.strip()
    env.filters["bool"] = bool
    env.filters["split"] = lambda x, sep=" ": x.split(sep) if isinstance(x, str) else x
    env.filters["difference"] = lambda a, b: [x for x in a if x not in b]
    env.filters["dict2items"] = lambda d, key_name="key", value_name="value": (
        [{key_name: k, value_name: v} for k, v in d.items()] if isinstance(d, Mapping) else d
    )
    env.filters["items2dict"] = lambda items, key_name="key", value_name="value": (
        {item[key_name]: item[value_name] for item in items} if isinstance(items, list) else items
    )
    env.filters["zip"] = lambda list1, *lists: list(zip(list1, *lists))
    env.filters["product"] = lambda list1, *lists: list(itertools.product(list1, *lists))
    env.filters["json_query"] = lambda data, query: jmespath.search(query, data)
    env.filters["extract"] = extract_filter
    env.filters["type_debug"] = lambda x: type(x).__name__

    def pathjoin_filter(path, *paths):
        if not paths and isinstance(path, (list, tuple)):
            return str(Path(*path))
        return str(Path(path, *paths))

    def to_yaml_filter(x):
        stream = io.StringIO()
        yaml.dump(x, stream)
        return stream.getvalue()

    env.filters["basename"] = lambda p: Path(p).name
    env.filters["dirname"] = lambda p: str(Path(p).parent)
    env.filters["pathjoin"] = pathjoin_filter
    env.filters["from_json"] = json.loads
    env.filters["to_json"] = json.dumps
    env.filters["to_nice_yaml"] = to_yaml_filter
    env.filters["to_yaml"] = to_yaml_filter
    env.filters["from_yaml"] = yaml.safe_load
    env.filters["ipaddr"] = ipaddr_filter
    env.filters["ipv4"] = ipv4_filter
    env.filters["ipv6"] = ipv6_filter
    env.filters["comment"] = comment_filter
    env.filters["combine"] = combine_filter
    env.filters["ansible.utils.ipaddr"] = ipaddr_filter
    env.filters["ansible.utils.ipv4"] = ipv4_filter
    env.filters["ansible.utils.ipv6"] = ipv6_filter
    env.filters["quote"] = shlex.quote
    env.filters["regex_replace"] = lambda value, pattern, replacement, ignorecase=False: re.sub(
        pattern, replacement, str(value), flags=re.IGNORECASE if ignorecase else 0
    )

    env.filters["selectattr"] = make_eager(jinja_filters.do_selectattr)
    env.filters["select"] = make_eager(jinja_filters.do_select)
    env.filters["rejectattr"] = make_eager(jinja_filters.do_rejectattr)
    env.filters["reject"] = make_eager(jinja_filters.do_reject)
    env.filters["map"] = make_eager(jinja_filters.do_map)

    def regex_search_filter(value, pattern, *groups, ignorecase=False, multiline=False):
        flags = 0
        if ignorecase:
            flags |= re.IGNORECASE
        if multiline:
            flags |= re.MULTILINE

        match = re.search(pattern, str(value), flags=flags)
        if not match:
            return None

        if groups:
            return tuple(match.group(g) for g in groups)

        return match.group(0)

    env.filters["regex_search"] = regex_search_filter

    def shuffle_filter(value, seed=None):
        result = list(value)
        if seed is not None:
            random.Random(seed).shuffle(result)
        else:
            random.shuffle(result)
        return result

    env.filters["shuffle"] = shuffle_filter

    def mandatory_filter(value, msg=None):
        if value is None or (isinstance(value, Undefined)):
            error_msg = msg or "Mandatory variable is undefined"
            raise ValueError(error_msg)
        return value

    env.filters["mandatory"] = mandatory_filter

    def ternary_filter(value, true_val, false_val, none_val=None):
        if value is None or isinstance(value, Undefined):
            return none_val if none_val is not None else false_val
        return true_val if value else false_val

    env.filters["ternary"] = ternary_filter

    env.tests["match"] = lambda value, pattern: bool(re.match(pattern, str(value)))
    env.tests["search"] = lambda value, pattern: bool(re.search(pattern, str(value)))
    env.tests["regex"] = lambda value, pattern: bool(re.search(pattern, str(value)))
    env.tests["undefined"] = lambda value: isinstance(value, AnsibleUndefined)
    env.tests["contains"] = lambda value, item: item in value
    env.tests["version"] = _version_test
    env.tests["changed"] = _changed_test
    env.tests["change"] = _changed_test
    env.tests["succeeded"] = lambda value: isinstance(value, dict) and not value.get("failed", False)
    env.tests["success"] = env.tests["succeeded"]
    env.tests["failed"] = lambda value: isinstance(value, dict) and value.get("failed", False)


@dataclass(frozen=True, slots=True)
class ExecutionContext:
    check_mode: bool
    diff_mode: bool


class PlanMetadata(TypedDict):
    files: dict[str, dict]
    host: str
    host_vars: dict
    group_vars: dict
    groups: dict[str, list[str]]
    check_mode: bool
    diff_mode: bool


class TaskResult(TypedDict):
    changed: bool
    failed: bool
    skipped: NotRequired[bool]
    msg: NotRequired[str]
    diff: NotRequired[list[str]]
    results: NotRequired[list[Any]]  # TODO: for register in a loop


COMMON_RETURN_FIELDS = set(TaskResult.__annotations__.keys())
