import functools
import glob as globmod
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TypeVar

from minijinja import Environment

from unsible import builtin_rules
from unsible.ansible_compat.compat_imports import load_plugin_with_compat
from unsible.ansible_config import resolve_plugin_paths
from unsible.jinja_compat import TemplateError, UndefinedError, make_env
from unsible.lib import (
    AnsibleHostvarsProxy,
    AnsibleUndefined,
    UnsibleOmit,
    register_ansible_filters,
)
from unsible.partial_evaluation import (
    JINJA_ENV,
    RegisteredVar,
    _render_template,
)
from unsible.play import find_role_base
from unsible.resolver import resolve_tasks_path as _resolve_tasks_path
from unsible.resolver import resolve_template_path as _resolve_template_path
from unsible.resolving_context import ResolvingContext
from unsible.rule import Rule
from unsible.task_def import TaskDef


class OverlayDict(Mapping[str, Any]):
    __slots__ = ("_parent", "_own")

    def __init__(self, parent: "Mapping[str, Any]", own: dict[str, Any]):
        self._parent = parent
        self._own = own

    def __getitem__(self, key: str) -> Any:
        try:
            return self._own[key]
        except KeyError:
            return self._parent[key]

    def __contains__(self, key: object) -> bool:
        return key in self._own or key in self._parent

    def __iter__(self) -> Iterator[str]:
        seen = set(self._own)
        yield from self._own
        for key in self._parent:
            if key not in seen:
                yield key

    def __len__(self) -> int:
        n = len(self._parent)
        for key in self._own:
            if key not in self._parent:
                n += 1
        return n

    def __setitem__(self, key: str, value: Any) -> None:
        self._own[key] = value

    def keys(self):
        return set(self._own) | set(self._parent.keys())


class AnsibleVarsProxy:
    """Proxy for Ansible's `vars` dict.
    Delegates lookups to ResolvingContext so that
    `vars["key"]` resolves the same way as `{{ key }}`
    """

    __slots__ = ("_get_ctx",)

    def __init__(self, get_ctx: "Callable[[], ResolvingContext]"):
        self._get_ctx = get_ctx

    def __getitem__(self, key: str) -> Any:
        try:
            return self._get_ctx()[key]
        except KeyError:
            return AnsibleUndefined(name=key)

    def __contains__(self, key: object) -> bool:
        return key in self._get_ctx()

    def __iter__(self):
        return iter(self._get_ctx())

    def __len__(self) -> int:
        return len(self._get_ctx())


T = TypeVar("T")

BUILTIN_SAFE_LOOKUPS = frozenset({"env", "file", "template", "file_exists"})

WarnCallback = Callable[[str, "Rule", "TaskDef"], None]


@dataclass(frozen=True, slots=True)
class Scope:
    static_vars: "dict[str, Any] | OverlayDict" = field(default_factory=dict)
    runtime_vars: list[str] = field(default_factory=list)
    pushed_cache: bool = False
    role: str | None = None


@functools.cache
def _collect_filter_plugins(playbook_dir: str) -> dict[str, Any]:
    filters: dict[str, Any] = {}
    for plugin_dir in resolve_plugin_paths(playbook_dir, "filter"):
        for py_file in plugin_dir.glob("*.py"):
            if py_file.name.startswith("_"):
                continue
            module_name = f"unsible_filter_{py_file.stem}"
            module = load_plugin_with_compat(py_file, module_name)
            if module and hasattr(module, "FilterModule"):
                filter_module = module.FilterModule()
                filters.update(filter_module.filters())
    return filters


@functools.cache
def load_filter_plugins(playbook_dir: str) -> None:
    filters = _collect_filter_plugins(playbook_dir)
    for name, func in filters.items():
        JINJA_ENV.add_filter(name, func)


def make_jinja_env(playbook_dir: str) -> Environment:
    load_filter_plugins(playbook_dir)
    env = make_env()
    register_ansible_filters(env)
    for name, func in _collect_filter_plugins(playbook_dir).items():
        env.add_filter(name, func)
    return env


class InventoryCache:
    def __init__(self) -> None:
        self._jinja_envs: dict[str, Environment] = {}

    def get_jinja_env(self, playbook_dir: str) -> Environment:
        if playbook_dir not in self._jinja_envs:
            self._jinja_envs[playbook_dir] = make_jinja_env(playbook_dir)
        return self._jinja_envs[playbook_dir]


class PlanContext:
    def __init__(
        self,
        host: str,
        hostvars: AnsibleHostvarsProxy,
        group_vars: dict,
        playbook_dir: str,
        groups: dict[str, list[str]],
        check_mode: bool,
        warn: WarnCallback,
        extra_vars: dict,
        safe_lookup_plugins: frozenset[str],
        inventory_dir: str,
        jinja_env: Environment,
    ):
        self.host = host
        self.playbook_dir = playbook_dir
        self.inventory_dir = inventory_dir
        self.groups = groups
        self.check_mode = check_mode
        self._warn = warn
        self._safe_lookup_plugins = safe_lookup_plugins
        self.safe_lookup_names = BUILTIN_SAFE_LOOKUPS | safe_lookup_plugins

        resolved_host_vars = hostvars[host]

        self.jinja_env = jinja_env
        self._jinja_globals = {
            **self.jinja_env.globals,
            "lookup": self._make_lookup_function(),
            "query": self._make_query_function(),
            "q": self._make_query_function(),
            "omit": UnsibleOmit(),
        }
        self._lookup_plugin_cache: dict[tuple[str, str | None], Any] = {}

        initial_vars = {
            **group_vars,
            **resolved_host_vars,
            "inventory_hostname": host,
            "inventory_hostname_short": host,
            "ansible_host": resolved_host_vars.get("ansible_host", host),
            "ansible_hostname": resolved_host_vars.get("ansible_hostname", host),
            "inventory_dir": self.inventory_dir,
            "groups": groups,
            "ansible_check_mode": check_mode,
            "ansible_managed": "Ansible managed",
            "hostvars": hostvars,
            "vars": AnsibleVarsProxy(self._get_resolving_context),
            **extra_vars,
        }

        initial_scope = Scope(static_vars=initial_vars)
        self._scope_stack: list[Scope] = [initial_scope]
        self._source_file_stack: list[str | None] = [None]
        self._runtime_var_registry: dict[str, RegisteredVar] = {}
        self._runtime_var_names: frozenset[str] | None = None

        self._resolving_context: ResolvingContext | None = None
        self._dynamic_accesses: set[str] = set()

        self.current_task_def: TaskDef | None = None
        self.on_template_loaded: Callable[[str], None] | None = None

    def warn(self, message: str, rule: Rule, task_def: "TaskDef"):
        self._warn(message, rule, task_def)

    def _raw_overlay(self, static_vars: "dict[str, Any] | OverlayDict", role: str | None) -> OverlayDict:
        if role:
            return OverlayDict(
                static_vars, {**self._jinja_globals, "role_path": os.path.join(self.playbook_dir, "roles", role)}
            )
        return OverlayDict(static_vars, self._jinja_globals)

    def _get_resolving_context(self) -> ResolvingContext:
        if self._resolving_context is None:
            self._resolving_context = ResolvingContext(
                raw_vars=self._raw_overlay(self.static_vars, self.role),
                jinja_env=self.jinja_env,
                runtime_var_registry=self._runtime_var_registry,
                safe_lookup_names=self.safe_lookup_names,
                dynamic_accesses=self._dynamic_accesses,
            )
        return self._resolving_context

    def push_scope(
        self,
        vars: dict[str, Any] | None = None,
        runtime_vars: list[str] | None = None,
        role: str | None = None,
    ):
        parent = self._scope_stack[-1]

        new_static = OverlayDict(parent.static_vars, vars) if vars else parent.static_vars
        effective_role = role if role is not None else parent.role
        context_changed = bool(vars) or effective_role != parent.role

        runtime_vars_list: list[str] = []
        if runtime_vars:
            for var_name in runtime_vars:
                self._runtime_var_registry[var_name] = RegisteredVar(module=None, var_name=var_name)
                runtime_vars_list.append(var_name)

        pushed_cache = False
        if context_changed:
            rc = self._get_resolving_context()
            rc.push_cache(self._raw_overlay(new_static, effective_role))
            pushed_cache = True

        new_scope = Scope(
            static_vars=new_static,
            runtime_vars=runtime_vars_list,
            pushed_cache=pushed_cache,
            role=effective_role,
        )
        self._scope_stack.append(new_scope)

    def pop_scope(self):
        if len(self._scope_stack) <= 1:
            raise RuntimeError("Cannot pop the root scope")
        scope = self._scope_stack.pop()
        for var_name in scope.runtime_vars:
            self._runtime_var_registry.pop(var_name, None)
        if scope.pushed_cache and self._resolving_context is not None:
            parent = self._scope_stack[-1]
            self._resolving_context.pop_cache(self._raw_overlay(parent.static_vars, parent.role))

    @contextmanager
    def scoped(
        self,
        vars: dict[str, Any] | None = None,
        runtime_vars: list[str] | None = None,
        role: str | None = None,
    ):
        self.push_scope(vars=vars, runtime_vars=runtime_vars, role=role)
        try:
            yield
        finally:
            self.pop_scope()

    @contextmanager
    def with_source_file(self, source_file: str | None):
        self._source_file_stack.append(source_file)
        try:
            yield
        finally:
            self._source_file_stack.pop()

    @property
    def current_scope(self) -> Scope:
        return self._scope_stack[-1]

    @property
    def static_var_names(self) -> set[str]:
        names: set[str] = set()
        for scope in self._scope_stack:
            names.update(scope.static_vars.keys())
        return names

    @property
    def static_vars(self) -> "dict[str, Any] | OverlayDict":
        return self._scope_stack[-1].static_vars

    @property
    def runtime_vars(self) -> dict[str, RegisteredVar]:
        return self._runtime_var_registry

    @property
    def role(self) -> str | None:
        return self.current_scope.role

    @property
    def source_file(self) -> str | None:
        return self._source_file_stack[-1]

    def register_static_var(self, name: str, value: Any):
        self.current_scope.static_vars[name] = value
        if self._resolving_context is not None:
            self._resolving_context.invalidate_current()

    def register_static_var_global(self, name: str, value: Any):
        for scope in self._scope_stack:
            scope.static_vars[name] = value
        if self._resolving_context is not None:
            self._resolving_context.invalidate_current()

    def register_runtime_var(self, name: str, module: str | None = None):
        self._runtime_var_registry[name] = RegisteredVar(module=module, var_name=name)

    def resolve_template_path(self, src: str) -> Path | None:
        return _resolve_template_path(src, self.playbook_dir, self.role, self.source_file)

    def resolve_vars_path(self, src: str) -> Path | None:
        return _resolve_vars_path(src, self.playbook_dir, self.role)

    def resolve_fileglob(self, pattern: str) -> list[str]:
        return _resolve_fileglob(pattern, self.playbook_dir, self.role)

    def resolve_tasks_path(self, src: str) -> Path | None:
        return _resolve_tasks_path(src, self.playbook_dir, self.role, self.source_file)

    def build_context(self, extra_vars: dict | None = None) -> ResolvingContext:
        ctx = self._get_resolving_context()
        if extra_vars:
            return ResolvingContext(
                raw_vars=OverlayDict(ctx._raw, extra_vars),
                jinja_env=self.jinja_env,
                runtime_var_registry=self._runtime_var_registry,
                safe_lookup_names=self.safe_lookup_names,
                dynamic_accesses=self._dynamic_accesses,
            )
        return ctx

    def _render_template_str(self, template: str, context: Mapping[str, Any]) -> str:
        try:
            return _render_template(self.jinja_env, template, context)
        except (UndefinedError, TemplateError):
            print(f"UndefinedError rendering template: {template!r}")
            raise

    def _make_lookup_function(self):
        def lookup(plugin: str, *args, **kwargs):
            return self._do_lookup(plugin, *args, **kwargs)

        return lookup

    def _make_query_function(self):
        def query(plugin: str, *args, **kwargs):
            result = self._do_lookup(plugin, *args, **kwargs)
            if isinstance(result, list):
                return result
            return [result] if result is not None else []

        return query

    def _find_lookup_plugin_file(self, plugin_name: str) -> Path | None:
        search_paths = []

        if self.role:
            role_base = find_role_base(self.playbook_dir)
            if role_base:
                role_plugins = role_base / self.role / "lookup_plugins"
                if role_plugins.exists():
                    search_paths.append(role_plugins)

        playbook_lookup_plugins = Path(self.playbook_dir) / "lookup_plugins"
        if playbook_lookup_plugins.exists():
            search_paths.append(playbook_lookup_plugins)

        search_paths.extend(resolve_plugin_paths(self.playbook_dir, "lookup"))

        for plugin_dir in search_paths:
            plugin_file = plugin_dir / f"{plugin_name}.py"
            if plugin_file.exists():
                return plugin_file

        return None

    def _load_lookup_plugin(self, plugin_name: str) -> Any | None:
        if plugin_name not in self._safe_lookup_plugins:
            return None

        cache_key = (plugin_name, self.role)

        if cache_key in self._lookup_plugin_cache:
            return self._lookup_plugin_cache[cache_key]

        plugin_file = self._find_lookup_plugin_file(plugin_name)
        if not plugin_file:
            return None

        module_name = f"unsible_lookup_{self.role or 'global'}_{plugin_name}"
        module = load_plugin_with_compat(plugin_file, module_name)

        if not module or not hasattr(module, "LookupModule"):
            return None

        lookup_instance = module.LookupModule()
        self._lookup_plugin_cache[cache_key] = lookup_instance
        return lookup_instance

    def _do_lookup(self, plugin: str, *args, **kwargs):
        assert self.current_task_def is not None, "current_task_def must be set when calling _do_lookup"

        if plugin == "env":
            if not args:
                raise ValueError("env lookup requires at least one environment variable name")
            if len(args) == 1:
                return os.environ.get(args[0], "")
            return [os.environ.get(var, "") for var in args]

        if plugin == "file":
            file_path = args[0] if args else kwargs.get("file")
            if file_path:
                candidates: list[str] = []
                if self.role:
                    role_base = find_role_base(self.playbook_dir)
                    if role_base:
                        candidates.append(os.path.join(role_base, self.role, "files", file_path))
                candidates.append(os.path.join(self.playbook_dir, "files", file_path))
                candidates.append(os.path.join(self.playbook_dir, file_path))
                candidates.append(os.path.expanduser(file_path))

                for c in candidates:
                    if os.path.exists(c):
                        return Path(c).read_text().strip()

                raise FileNotFoundError(f"Could not find file '{file_path}' in lookup paths {candidates}")

        if plugin == "template":
            template_path = args[0] if args else kwargs.get("template")
            if template_path:
                resolved_path = self.resolve_template_path(template_path)
                if not resolved_path:
                    raise FileNotFoundError(f"Could not find template '{template_path}'")

                template_content = resolved_path.read_text()
                if self.on_template_loaded:
                    self.on_template_loaded(template_content)
                render_context = self.build_context()
                return self._render_template_str(template_content, render_context)
            else:
                raise ValueError("No template path?")

        if plugin == "file_exists":
            file_path = args[0] if args else kwargs.get("file")
            if file_path:
                if self.source_file:
                    source_dir = os.path.dirname(self.source_file)
                    if os.path.exists(os.path.join(source_dir, file_path)):
                        return True

                if self.role:
                    role_base = find_role_base(self.playbook_dir)
                    if role_base and os.path.exists(os.path.join(role_base, self.role, file_path)):
                        return True

                return os.path.exists(os.path.join(self.playbook_dir, file_path))
            return False

        lookup_instance = self._load_lookup_plugin(plugin)
        if lookup_instance:
            result = lookup_instance.run(list(args), variables=self.build_context(), **kwargs)
            return result[0] if len(result) == 1 else result

        self.warn(
            f"Lookup plugin '{plugin}' not implemented",
            builtin_rules.NOT_IMPLEMENTED,
            self.current_task_def,
        )
        return None


@functools.cache
def _vars_search_roots(playbook_dir: str, role: str | None) -> tuple[str, ...]:
    roots: list[str] = []
    if role:
        role_base = find_role_base(playbook_dir)
        if role_base:
            roots.append(os.path.join(role_base, role, "vars"))
    roots.append(playbook_dir)
    roots.append(os.path.join(playbook_dir, "vars"))
    return tuple(roots)


@functools.cache
def _resolve_vars_path(src: str, playbook_dir: str, role: str | None) -> Path | None:
    if os.path.isabs(src):
        return Path(src) if os.path.exists(src) else None

    for root in _vars_search_roots(playbook_dir, role):
        candidate = os.path.join(root, src)
        if os.path.exists(candidate):
            return Path(candidate)

    return None


def _resolve_fileglob(pattern: str, playbook_dir: str, role: str | None) -> list[str]:
    if os.path.isabs(pattern):
        return sorted(globmod.glob(pattern))

    roots: list[str] = []
    if role:
        role_base = find_role_base(playbook_dir)
        if role_base:
            roots.append(os.path.join(role_base, role, "files"))
    roots.append(os.path.join(playbook_dir, "files"))
    roots.append(playbook_dir)

    for root in roots:
        matches = sorted(globmod.glob(os.path.join(root, pattern)))
        if matches:
            return matches
    return []
