from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Iterator

from jinja2 import Environment

from unsible.partial_evaluation import (
    AnalyzedValue,
    RegisteredVar,
    RuntimeTemplate,
    _eval_compiled_expression,
    _find_optional_vars,
    _render_compiled_template,
)


@dataclass(frozen=True, slots=True)
class Unresolved:
    var: str
    template: str
    missing: frozenset[str] = frozenset()
    deps: tuple["Unresolved", ...] = ()

    def all_undefined(self) -> frozenset[str]:
        result = set(self.missing)
        for dep in self.deps:
            result.update(dep.all_undefined())
        return frozenset(result)

    def notes(self) -> list[str]:
        out: list[str] = [f"'{self.var}' expands to `{self.template}`"]
        for m in sorted(self.missing):
            out.append(f"'{m}' is undefined")
        for dep in self.deps:
            out.extend(dep.notes())
        return out


class ResolvingContext(Mapping[str, Any]):
    def __init__(
        self,
        raw_vars: Mapping[str, Any],
        runtime_var_registry: dict[str, RegisteredVar],
        jinja_env: Environment,
        safe_lookup_names: frozenset[str],
    ):
        self._raw = raw_vars
        self._cache_stack: list[dict[str, Any]] = [{}]
        self._runtime_var_registry = runtime_var_registry
        self._jinja_env = jinja_env
        self._safe_lookup_names = safe_lookup_names
        self._resolving: set[str] = set()

    def __getitem__(self, key: str) -> Any:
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

    def _resolve(self, key: str, value: Any) -> Any:
        if isinstance(value, RuntimeTemplate):
            return value

        if isinstance(value, (dict, list)):
            return self._resolve_nested(value)

        if not isinstance(value, str) or ("{{" not in value and "{%" not in value):
            return value

        if key in self._resolving:
            chain = " -> ".join(self._resolving)
            raise ValueError(f"Circular variable reference: {chain} -> {key}")

        self._resolving.add(key)
        try:
            analyzed = AnalyzedValue.from_string(value)
            if not analyzed.analysis.has_templates:
                return value

            runtime_names = frozenset(self._runtime_var_registry)
            if analyzed.analysis.uses_runtime_vars(runtime_names):
                return value
            if analyzed.analysis.uses_runtime_lookups(self._safe_lookup_names):
                return value

            optional = _find_optional_vars(analyzed.analysis.ast)
            required = analyzed.analysis.all_vars - optional
            missing = frozenset(v for v in required if v not in self._raw and v not in runtime_names)
            if missing:
                return Unresolved(var=key, template=value, missing=missing)

            unresolved_deps: list[Unresolved] = []
            for var in required:
                dep = self[var]
                if isinstance(dep, Unresolved):
                    unresolved_deps.append(dep)
                elif isinstance(dep, RuntimeTemplate):
                    return RuntimeTemplate(raw=value)
            if unresolved_deps:
                return Unresolved(var=key, template=value, deps=tuple(unresolved_deps))

            try:
                if analyzed.compiled_expression is not None:
                    return _eval_compiled_expression(self._jinja_env, analyzed.compiled_expression, self)
                return _render_compiled_template(self._jinja_env, analyzed.compiled_template, self)
            except Exception:
                return value
        finally:
            self._resolving.discard(key)

    def _resolve_nested(self, value: Any) -> Any:
        if isinstance(value, str):
            if "{{" not in value and "{%" not in value:
                return value

            analyzed = AnalyzedValue.from_string(value)
            if not analyzed.analysis.has_templates:
                return value

            runtime_names = frozenset(self._runtime_var_registry)
            if analyzed.analysis.uses_runtime_vars(runtime_names):
                return value
            if analyzed.analysis.uses_runtime_lookups(self._safe_lookup_names):
                return value

            try:
                return _render_compiled_template(self._jinja_env, analyzed.compiled_template, self)
            except Exception:
                return value

        elif isinstance(value, dict):
            dict_changed = False
            dict_result: dict[str, Any] = {}
            for k, v in value.items():
                new_v = self._resolve_nested(v)
                if new_v is not v:
                    dict_changed = True
                dict_result[k] = new_v
            return dict_result if dict_changed else value

        elif isinstance(value, list):
            list_changed = False
            list_result: list[Any] = []
            for item in value:
                new_item = self._resolve_nested(item)
                if new_item is not item:
                    list_changed = True
                list_result.append(new_item)
            return list_result if list_changed else value

        else:
            return value
