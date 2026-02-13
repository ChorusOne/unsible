import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TypeVar

from jinja2 import Environment

from unsible import builtin_rules
from unsible.ansible_compat.compat_imports import load_plugin_with_compat
from unsible.ansible_config import resolve_plugin_paths
from unsible.lib import (
    AnsibleUndefined,
    UnsibleOmit,
    register_ansible_filters,
)
from unsible.partial_evaluation import (
    JINJA_ENV,
    AnalyzedValue,
    RegisteredVar,
    _eval_compiled_expression,
    _find_optional_vars,
    _render_compiled_template,
    _render_template,
    analyze_template,
)
from unsible.play import find_role_base
from unsible.resolver import resolve_tasks_path as _resolve_tasks_path
from unsible.resolver import resolve_template_path as _resolve_template_path
from unsible.rule import Rule
from unsible.task_def import TaskDef

T = TypeVar("T")

BUILTIN_SAFE_LOOKUPS = frozenset({"env", "file", "template", "file_exists"})

WarnCallback = Callable[[str, "Rule", "TaskDef"], None]


@dataclass(frozen=True, slots=True)
class Scope:
    static_vars: dict[str, Any] = field(default_factory=dict)
    runtime_vars: list[str] = field(default_factory=list)
    changed_var_names: set[str] = field(default_factory=set)
    role: str | None = None
    source_file: str | None = None


def _collect_deps(value: Any) -> frozenset[str]:
    result: set[str] = set()
    _collect_deps_into(value, result)
    return frozenset(result)


def _collect_deps_into(value: Any, out: set[str]) -> None:
    if isinstance(value, str):
        if "{{" not in value and "{%" not in value:
            return
        out.update(analyze_template(value).all_vars)
    elif isinstance(value, dict):
        for v in value.values():
            _collect_deps_into(v, out)
    elif isinstance(value, list):
        for item in value:
            _collect_deps_into(item, out)


ScannedVarDeps = tuple[dict[str, frozenset[str]], set[str]]


def _scan_var_deps(
    vars_dict: dict[str, Any],
) -> ScannedVarDeps:
    template_deps: dict[str, frozenset[str]] = {}
    nested_template_keys: set[str] = set()
    for key, value in vars_dict.items():
        if isinstance(value, str) and ("{{" in value or "{%" in value):
            deps = analyze_template(value).all_vars
            if deps:
                template_deps[key] = deps
        elif isinstance(value, (dict, list)):
            deps = _collect_deps(value)
            if deps:
                template_deps[key] = deps
                nested_template_keys.add(key)
    return template_deps, nested_template_keys


def scan_shared_var_deps(*var_dicts: dict[str, Any]) -> ScannedVarDeps:
    merged: dict[str, Any] = {}
    for d in var_dicts:
        merged.update(d)
    return _scan_var_deps(merged)


def make_jinja_env(playbook_dir: str) -> Environment:
    env = Environment(undefined=AnsibleUndefined)
    register_ansible_filters(env)
    for plugin_dir in resolve_plugin_paths(playbook_dir, "filter"):
        for py_file in plugin_dir.glob("*.py"):
            if py_file.name.startswith("_"):
                continue
            module_name = f"unsible_filter_{py_file.stem}"
            try:
                module = load_plugin_with_compat(py_file, module_name)
                if module and hasattr(module, "FilterModule"):
                    filter_module = module.FilterModule()
                    filters = filter_module.filters()
                    env.filters.update(filters)
                    JINJA_ENV.filters.update(filters)
            except Exception as e:
                print(f"Warning: Failed to load filter plugin {py_file}: {e}", file=sys.stderr)
    return env


class InventoryCache:
    def __init__(self, all_group_vars: dict, extra_vars: dict) -> None:
        self._base_deps: ScannedVarDeps = scan_shared_var_deps(all_group_vars, extra_vars)
        self._jinja_envs: dict[str, Environment] = {}
        self._play_deps: ScannedVarDeps = ({}, set())
        self._play_var_keys: frozenset[str] = frozenset()
        self._host_inv_deps: dict[str, ScannedVarDeps] = {}
        self._host_scanned_keys: dict[str, set[str]] = {}

    def get_jinja_env(self, playbook_dir: str) -> Environment:
        if playbook_dir not in self._jinja_envs:
            self._jinja_envs[playbook_dir] = make_jinja_env(playbook_dir)
        return self._jinja_envs[playbook_dir]

    def prepare_play(self, play_vars: dict) -> None:
        self._play_var_keys = frozenset(play_vars.keys())
        self._play_deps = _scan_var_deps(play_vars)

    def get_merged_deps(self, host: str, host_vars: dict) -> ScannedVarDeps:
        full = host_vars.get(host, {})
        inv_keys = set(full.keys()) - self._play_var_keys

        if host not in self._host_inv_deps:
            self._host_inv_deps[host] = _scan_var_deps({k: full[k] for k in inv_keys})
            self._host_scanned_keys[host] = inv_keys
        else:
            new_keys = inv_keys - self._host_scanned_keys[host]
            if new_keys:
                new_dep = _scan_var_deps({k: full[k] for k in new_keys})
                old = self._host_inv_deps[host]
                self._host_inv_deps[host] = ({**old[0], **new_dep[0]}, old[1] | new_dep[1])
                self._host_scanned_keys[host] |= new_keys

        base = self._base_deps
        play = self._play_deps
        host_dep = self._host_inv_deps[host]
        merged_deps = {**base[0], **host_dep[0], **play[0]}
        merged_nested = base[1] | host_dep[1] | play[1]
        return (merged_deps, merged_nested)


class PlanContext:
    def __init__(
        self,
        host: str,
        host_vars: dict,
        group_vars: dict,
        playbook_dir: str,
        groups: dict[str, list[str]],
        check_mode: bool,
        warn: WarnCallback,
        extra_vars: dict,
        safe_lookup_plugins: frozenset[str],
        inventory_dir: str,
        shared_var_deps: ScannedVarDeps,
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

        resolved_host_vars = host_vars.get(host, {})

        self.jinja_env = jinja_env
        self._jinja_globals = {
            **self.jinja_env.globals,
            "lookup": self._make_lookup_function(),
            "query": self._make_query_function(),
            "q": self._make_query_function(),
            "omit": UnsibleOmit(),
        }

        self._lookup_plugin_cache: dict[tuple[str, str | None], Any] = {}
        self._mutation_gen: int = 0
        self._scope_gen: int = 0
        self._var_mutated_at: dict[str, int] = {}
        self._var_cache: dict[str, tuple[Any, int]] = {}
        self._context_cache: tuple[dict[str, Any], int] | None = None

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
            "hostvars": {},
            **extra_vars,
        }

        self._template_deps, self._nested_template_keys = shared_var_deps

        initial_scope = Scope(static_vars=initial_vars)
        self._scope_stack: list[Scope] = [initial_scope]
        self._runtime_var_registry: dict[str, RegisteredVar] = {
            "vars": RegisteredVar(module=None, var_name="vars"),
            "ansible_kernel": RegisteredVar(module=None, var_name="ansible_kernel"),
        }

        self.current_task_def: TaskDef | None = None

    def warn(self, message: str, rule: Rule, task_def: "TaskDef"):
        self._warn(message, rule, task_def)

    def _invalidate_caches(self):
        self._scope_gen += 1
        self._context_cache = None

    def _mark_vars_mutated(self, names: set[str]):
        self._mutation_gen += 1
        for name in names:
            self._var_mutated_at[name] = self._mutation_gen

    def push_scope(
        self,
        vars: dict[str, Any] | None = None,
        runtime_vars: list[str] | None = None,
        role: str | None = None,
        source_file: str | None = None,
    ):
        parent = self._scope_stack[-1]

        new_static = parent.static_vars.copy()
        changed_var_names = set()
        context_changed = False
        if vars:
            new_static.update(vars)
            changed_var_names = set(vars.keys())
            self._mark_vars_mutated(changed_var_names)
            context_changed = True

        effective_role = role if role is not None else parent.role
        if effective_role != parent.role:
            context_changed = True

        if context_changed:
            self._invalidate_caches()

        runtime_vars_list = []
        if runtime_vars:
            for var_name in runtime_vars:
                self._runtime_var_registry[var_name] = RegisteredVar(module=None, var_name=var_name)
                runtime_vars_list.append(var_name)

        new_scope = Scope(
            static_vars=new_static,
            runtime_vars=runtime_vars_list,
            changed_var_names=changed_var_names,
            role=effective_role,
            source_file=source_file if source_file is not None else parent.source_file,
        )
        self._scope_stack.append(new_scope)

    def pop_scope(self):
        if len(self._scope_stack) <= 1:
            raise RuntimeError("Cannot pop the root scope")
        scope = self._scope_stack.pop()
        for var_name in scope.runtime_vars:
            self._runtime_var_registry.pop(var_name, None)
        context_changed = bool(scope.changed_var_names)
        if scope.changed_var_names:
            self._mark_vars_mutated(scope.changed_var_names)
        if not context_changed and scope.role != self._scope_stack[-1].role:
            context_changed = True
        if context_changed:
            self._invalidate_caches()

    @contextmanager
    def scoped(
        self,
        vars: dict[str, Any] | None = None,
        runtime_vars: list[str] | None = None,
        role: str | None = None,
        source_file: str | None = None,
    ):
        self.push_scope(vars=vars, runtime_vars=runtime_vars, role=role, source_file=source_file)
        try:
            yield
        finally:
            self.pop_scope()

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
    def static_vars(self) -> dict[str, Any]:
        return self._scope_stack[-1].static_vars

    @property
    def runtime_vars(self) -> dict[str, RegisteredVar]:
        return self._runtime_var_registry

    @property
    def role(self) -> str | None:
        return self.current_scope.role

    @property
    def source_file(self) -> str | None:
        return self.current_scope.source_file

    def register_static_var(self, name: str, value: Any):
        self.current_scope.static_vars[name] = value
        self._invalidate_caches()

    def register_static_var_global(self, name: str, value: Any):
        for scope in self._scope_stack:
            scope.static_vars[name] = value
        self._invalidate_caches()
        self._mark_vars_mutated({name})
        self._update_var_deps(name, value)

    def _update_var_deps(self, name: str, value: Any):
        if isinstance(value, str) and ("{{" in value or "{%" in value):
            deps = analyze_template(value).all_vars
            if deps:
                self._template_deps[name] = deps
            else:
                self._template_deps.pop(name, None)
            self._nested_template_keys.discard(name)
        elif isinstance(value, (dict, list)):
            deps = _collect_deps(value)
            if deps:
                self._template_deps[name] = deps
                self._nested_template_keys.add(name)
            else:
                self._template_deps.pop(name, None)
                self._nested_template_keys.discard(name)
        else:
            self._template_deps.pop(name, None)
            self._nested_template_keys.discard(name)

    def register_runtime_var(self, name: str, module: str | None = None):
        self._runtime_var_registry[name] = RegisteredVar(module=module, var_name=name)

    def resolve_template_path(self, src: str) -> Path | None:
        return _resolve_template_path(src, self.playbook_dir, self.role, self.source_file)

    def resolve_vars_path(self, src: str) -> Path | None:
        p = Path(src)
        if p.is_absolute():
            return p if p.exists() else None

        search_paths = []

        if self.role:
            role_base = find_role_base(self.playbook_dir)
            if role_base:
                search_paths.append(Path(role_base) / self.role / "vars" / src)

        search_paths.extend(
            [
                Path(self.playbook_dir) / src,
                Path(self.playbook_dir) / "vars" / src,
            ]
        )

        for path in search_paths:
            if path.exists():
                return path

        return None

    def resolve_tasks_path(self, src: str) -> Path | None:
        return _resolve_tasks_path(src, self.playbook_dir, self.role, self.source_file)

    def build_context(self, extra_vars: dict | None = None) -> dict:
        if extra_vars is None and self._context_cache is not None:
            cached_ctx, cached_gen = self._context_cache
            if cached_gen == self._scope_gen:
                return cached_ctx

        static = self.static_vars
        context_data = {
            **self._jinja_globals,
            **static,
            "inventory_hostname": self.host,
            "inventory_hostname_short": self.host,
            "inventory_dir": self.inventory_dir,
            "groups": self.groups,
            "ansible_check_mode": self.check_mode,
            "ansible_managed": "Ansible managed",
        }
        if extra_vars:
            context_data.update(extra_vars)
        context_data.setdefault("ansible_host", self.host)
        context_data.setdefault("ansible_hostname", self.host)
        if self.role:
            context_data["role_path"] = str(Path(self.playbook_dir) / "roles" / self.role)

        # If a var has a dep chain that's more than 30 deep
        # it doesn't deserve to work
        for _ in range(30):
            changed = False
            for key, deps in self._template_deps.items():
                if any(isinstance(dv := context_data.get(dep), str) and "{{" in dv for dep in deps):
                    continue

                value = context_data.get(key)

                if isinstance(value, str) and "{{" in value:
                    cached = self._var_cache.get(key)
                    if cached is not None:
                        cached_val, cached_gen = cached
                        if all(self._var_mutated_at.get(dep, 0) <= cached_gen for dep in deps):
                            if cached_val != value:
                                changed = True
                                context_data[key] = cached_val
                            continue

                    new_val = self._eval_simple_template(value, context_data)
                    old_cached_val = cached[0] if cached is not None else None
                    self._var_cache[key] = (new_val, self._mutation_gen)

                    if old_cached_val is None or new_val != old_cached_val:
                        self._mutation_gen += 1
                        self._var_mutated_at[key] = self._mutation_gen
                        self._var_cache[key] = (new_val, self._mutation_gen)

                    if new_val != value:
                        changed = True
                        context_data[key] = new_val

                elif isinstance(value, (dict, list)):
                    cache_key = f"struct:{key}"
                    cached = self._var_cache.get(cache_key)
                    if cached is not None:
                        cached_val, cached_gen = cached
                        if all(self._var_mutated_at.get(dep, 0) <= cached_gen for dep in deps):
                            if cached_val is not value:
                                context_data[key] = cached_val
                            continue

                    new_nested = self._render_nested_templates(value, context_data)
                    self._var_cache[cache_key] = (new_nested, self._mutation_gen)
                    if new_nested is not value:
                        changed = True
                        context_data[key] = new_nested

            if not changed:
                break

        if extra_vars is None:
            self._context_cache = (context_data, self._scope_gen)

        return context_data

    def _eval_simple_template(self, value: str, context: dict) -> Any:
        analyzed = AnalyzedValue.from_string(value)
        if not analyzed.analysis.has_templates:
            return value
        if analyzed.analysis.uses_runtime_vars(frozenset(self.runtime_vars)):
            return value
        if analyzed.analysis.uses_runtime_lookups(self.safe_lookup_names):
            return value
        optional = _find_optional_vars(analyzed.analysis.ast)
        required = analyzed.analysis.all_vars - optional
        if required - frozenset(context) - frozenset(self._runtime_var_registry):
            return value
        if analyzed.compiled_expression is not None:
            return _eval_compiled_expression(self.jinja_env, analyzed.compiled_expression, context)
        return _render_compiled_template(self.jinja_env, analyzed.compiled_template, context)

    def _render_template_str(self, template: str, context: dict) -> str:
        return _render_template(self.jinja_env, template, context)

    def _render_nested_templates(self, value: Any, context: dict) -> Any:
        if isinstance(value, str):
            analyzed = AnalyzedValue.from_string(value)
            if not analyzed.analysis.has_templates:
                return value

            runtime_var_names = frozenset(self._runtime_var_registry)
            if analyzed.analysis.uses_runtime_vars(runtime_var_names):
                return value
            if analyzed.analysis.uses_runtime_lookups(self.safe_lookup_names):
                return value

            return _render_compiled_template(self.jinja_env, analyzed.compiled_template, context)

        elif isinstance(value, dict):
            dict_changed = False
            dict_result: dict[str, Any] = {}
            for k, v in value.items():
                new_v = self._render_nested_templates(v, context)
                if new_v is not v:
                    dict_changed = True
                dict_result[k] = new_v
            return dict_result if dict_changed else value

        elif isinstance(value, list):
            list_changed = False
            list_result: list[Any] = []
            for item in value:
                new_item = self._render_nested_templates(item, context)
                if new_item is not item:
                    list_changed = True
                list_result.append(new_item)
            return list_result if list_changed else value

        else:
            return value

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
                role_plugins = Path(role_base) / self.role / "lookup_plugins"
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
                search_paths = []

                if self.role:
                    role_base = find_role_base(self.playbook_dir)
                    if role_base:
                        search_paths.append(Path(role_base) / self.role / "files" / file_path)

                search_paths.extend(
                    [
                        Path(self.playbook_dir) / "files" / file_path,
                        Path(self.playbook_dir) / file_path,
                        Path(file_path).expanduser(),
                    ]
                )

                for path in search_paths:
                    if path.exists():
                        return path.read_text().strip()

                raise FileNotFoundError(f"Could not find file '{file_path}' in lookup paths {search_paths}")

        if plugin == "template":
            template_path = args[0] if args else kwargs.get("template")
            if template_path:
                resolved_path = self.resolve_template_path(template_path)
                if not resolved_path:
                    raise FileNotFoundError(f"Could not find template '{template_path}'")

                template_content = resolved_path.read_text()
                render_context = self.build_context()
                return self._render_template_str(template_content, render_context)
            else:
                raise ValueError("No template path?")

        if plugin == "file_exists":
            file_path = args[0] if args else kwargs.get("file")
            if file_path:
                if self.role:
                    role_base = find_role_base(self.playbook_dir)
                    if role_base:
                        role_path = Path(role_base) / self.role / file_path
                        if role_path.exists():
                            return True

                return (Path(self.playbook_dir) / file_path).exists()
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
