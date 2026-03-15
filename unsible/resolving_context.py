from collections.abc import Iterator, Mapping
from typing import Any

from minijinja import Environment

from unsible.jinja_compat import TemplateError, UndefinedError
from unsible.template_runtime import (
    AnalyzedValue,
    RegisteredVar,
    RuntimeTemplate,
    Unresolved,
    _eval_compiled_expression,
    _render_compiled_template,
)


class LazyResolvedDict(Mapping[str, Any]):
    __slots__ = ("_raw", "_path", "_context")

    def __init__(self, raw: dict[str, Any], path: str, context: "ResolvingContext") -> None:
        self._raw = raw
        self._path = path
        self._context = context

    def __getitem__(self, key: str) -> Any:
        return self._context._resolve_nested(self._raw[key], f"{self._path}.{key}")

    def __contains__(self, key: object) -> bool:
        return key in self._raw

    def __iter__(self) -> Iterator[str]:
        return iter(self._raw)

    def __len__(self) -> int:
        return len(self._raw)

    def _resolved(self) -> dict[str, Any]:
        return {k: self._context._resolve_nested(v, f"{self._path}.{k}") for k, v in self._raw.items()}

    def items(self):
        return self._resolved().items()

    def values(self):
        return self._resolved().values()

    def keys(self):
        return self._raw.keys()


class ResolvingContext(Mapping[str, Any]):
    def __init__(
        self,
        raw_vars: Mapping[str, Any],
        runtime_var_registry: dict[str, RegisteredVar],
        jinja_env: Environment,
        safe_lookup_names: frozenset[str],
        dynamic_accesses: set[str] | None = None,
    ):
        self._raw = raw_vars
        self._cache_stack: list[dict[str, Any]] = [{}]
        self._runtime_var_registry = runtime_var_registry
        self._jinja_env = jinja_env
        self._safe_lookup_names = safe_lookup_names
        self._resolving: set[str] = set()
        self._dynamic_accesses = dynamic_accesses

    def __getitem__(self, key: str) -> Any:
        if self._dynamic_accesses is not None:
            self._dynamic_accesses.add(key)
        return self.resolve_without_tracking(key)

    def __contains__(self, key: object) -> bool:
        return key in self._raw

    def __iter__(self) -> Iterator[str]:
        return iter(self._raw)

    def __len__(self) -> int:
        return len(self._raw)

    def push_cache(self, new_raw: Mapping[str, Any]) -> None:
        self._raw = new_raw
        self._cache_stack.append({})

    def pop_cache(self, new_raw: Mapping[str, Any]) -> None:
        if len(self._cache_stack) > 1:
            self._cache_stack.pop()
        self._raw = new_raw

    def invalidate_current(self) -> None:
        self._cache_stack[-1].clear()

    def resolve_without_tracking(self, key: str) -> Any:
        top = self._cache_stack[-1]
        if key in top:
            return top[key]
        if key not in self._raw:
            raise KeyError(key)
        raw = self._raw[key]
        for layer in self._cache_stack[:-1]:
            if key in layer and layer[key] is raw:
                return raw
        resolved = self._resolve(key, raw)
        top[key] = resolved
        return resolved

    def resolve_for_validation(self, key: str) -> Any:
        if key not in self._raw:
            raise KeyError(key)
        raw = self._raw[key]
        if isinstance(raw, (dict, list)):
            return raw
        return self.resolve_without_tracking(key)

    def is_effectively_unresolved(self, key: str) -> bool:
        if key not in self._raw:
            return True
        raw = self._raw[key]
        if isinstance(raw, (dict, list)):
            return _has_unresolved(self._resolve_nested(raw, key))
        resolved = self.resolve_without_tracking(key)
        if isinstance(resolved, Unresolved):
            return True
        if isinstance(resolved, (dict, list)):
            return _has_unresolved(resolved)
        return False

    def find_missing_in_nested(self, key: str, value: Any) -> list[Unresolved]:
        return self._find_missing_in_nested(value, key)

    def _find_missing_in_nested(self, value: Any, path: str) -> list[Unresolved]:
        if isinstance(value, str):
            if "{{" not in value and "{%" not in value:
                return []
            analyzed = AnalyzedValue.from_string(value)
            if not analyzed.analysis.has_templates:
                return []
            runtime_names = frozenset(self._runtime_var_registry)
            if analyzed.analysis.uses_runtime_vars(runtime_names):
                return []
            if analyzed.analysis.uses_runtime_lookups(self._safe_lookup_names):
                return []
            required = analyzed.analysis.all_vars - analyzed.analysis.optional_vars
            missing = frozenset(v for v in required if v not in self._raw and v not in runtime_names)
            if missing:
                return [Unresolved(var=path, template=value, missing=missing)]
            return []
        elif isinstance(value, dict):
            results: list[Unresolved] = []
            for k, v in value.items():
                results.extend(self._find_missing_in_nested(v, f"{path}.{k}"))
            return results
        elif isinstance(value, list):
            results = []
            for i, item in enumerate(value):
                results.extend(self._find_missing_in_nested(item, f"{path}[{i}]"))
            return results
        return []

    def _resolve_str(self, key: str, value: str) -> Any:
        analyzed = AnalyzedValue.from_string(value)
        if not analyzed.analysis.has_templates:
            return value

        runtime_names = frozenset(self._runtime_var_registry)
        if analyzed.analysis.uses_runtime_vars(runtime_names):
            return RuntimeTemplate(raw=value)
        if analyzed.analysis.uses_runtime_lookups(self._safe_lookup_names):
            return RuntimeTemplate(raw=value)

        required = analyzed.analysis.all_vars - analyzed.analysis.optional_vars
        missing = frozenset(v for v in required if v not in self._raw and v not in runtime_names)
        if missing:
            return Unresolved(var=key, template=value, missing=missing)

        unresolved_deps: list[Unresolved] = []
        for var in required:
            dep = self.resolve_without_tracking(var) if var in self._raw else self[var]
            if isinstance(dep, Unresolved):
                unresolved_deps.append(dep)
            elif isinstance(dep, RuntimeTemplate):
                return RuntimeTemplate(raw=value)
        if unresolved_deps:
            return Unresolved(var=key, template=value, deps=tuple(unresolved_deps))

        try:
            if analyzed.expression_source is not None:
                return _eval_compiled_expression(self._jinja_env, analyzed.expression_source, self)
            return _render_compiled_template(self._jinja_env, analyzed.template_source, self)
        except (UndefinedError, TemplateError, TypeError, ValueError, AttributeError) as e:
            return Unresolved(var=key, template=value, missing=frozenset(), render_error=e)

    def _resolve(self, key: str, value: Any) -> Any:
        if isinstance(value, RuntimeTemplate):
            return value

        if isinstance(value, dict):
            return LazyResolvedDict(value, key, self)

        if isinstance(value, list):
            return self._resolve_nested(value, key)

        if not isinstance(value, str) or ("{{" not in value and "{%" not in value):
            return value

        if key in self._resolving:
            chain = " -> ".join(self._resolving)
            return Unresolved(
                var=key,
                template=value,
                missing=frozenset(),
                render_error=ValueError(f"Circular variable reference: {chain} -> {key}"),
            )

        self._resolving.add(key)
        try:
            return self._resolve_str(key, value)
        finally:
            self._resolving.discard(key)

    def _resolve_nested(self, value: Any, path: str) -> Any:
        if isinstance(value, str):
            if "{{" not in value and "{%" not in value:
                return value
            return self._resolve_str(path, value)

        elif isinstance(value, dict):
            dict_changed = False
            dict_result: dict[str, Any] = {}
            for k, v in value.items():
                sub_path = f"{path}.{k}"
                new_v = self._resolve_nested(v, sub_path)
                if new_v is not v:
                    dict_changed = True
                dict_result[k] = new_v
            return dict_result if dict_changed else value

        elif isinstance(value, list):
            list_changed = False
            list_result: list[Any] = []
            for i, item in enumerate(value):
                sub_path = f"{path}[{i}]"
                new_item = self._resolve_nested(item, sub_path)
                if new_item is not item:
                    list_changed = True
                list_result.append(new_item)
            return list_result if list_changed else value

        else:
            return value


def _has_unresolved(value: Any) -> bool:
    if isinstance(value, Unresolved):
        return True
    if isinstance(value, dict):
        return any(_has_unresolved(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_unresolved(item) for item in value)
    return False
