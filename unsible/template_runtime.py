import functools
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

from jinja2 import Environment
from jinja2.runtime import Context
from jinja2.utils import consume

from unsible.marked_yaml import MarkedStr


@dataclass(frozen=True, slots=True)
class Unresolved:
    var: str
    template: str
    missing: frozenset[str] = frozenset()
    deps: tuple["Unresolved", ...] = ()
    render_error: Exception | None = None

    def all_undefined(self) -> frozenset[str]:
        result = set(self.missing)
        for dep in self.deps:
            result.update(dep.all_undefined())
        return frozenset(result)

    def notes(self) -> list[str]:
        out: list[str] = []
        if self.template:
            out.append(f"'{self.var}' expands to `{self.template}`")
        for m in sorted(self.missing):
            out.append(f"'{m}' is undefined")
        for dep in self.deps:
            out.extend(dep.notes())
        return out


@dataclass(frozen=True, slots=True)
class RuntimeTemplate:
    raw: Any


@dataclass(frozen=True, slots=True)
class RegisteredVar:
    module: str | None
    var_name: str


@dataclass(frozen=True, slots=True)
class AnalyzedValue:
    raw: MarkedStr | str
    analysis: Any
    is_expression: bool

    @property
    def compiled_expression(self) -> Any:
        from unsible.partial_evaluation import _get_compiled_expression

        return _get_compiled_expression(self.raw, self.is_expression)

    @property
    def compiled_template(self) -> Any:
        from unsible.partial_evaluation import _get_compiled_template

        return _get_compiled_template(self.raw, self.is_expression)

    @staticmethod
    def from_string(raw: MarkedStr | str, is_expression: bool = False) -> "AnalyzedValue":
        from unsible.partial_evaluation import analyze_template

        analysis = analyze_template(raw, is_expression)
        return AnalyzedValue(raw=raw, analysis=analysis, is_expression=is_expression)


@functools.cache
def _get_root_func(env: Environment, code: Any) -> Any:
    ns: dict[str, Any] = {"environment": env, "__file__": code.co_filename}
    exec(code, ns)
    return ns["root"]


def _eval_compiled_expression(env: Environment, code: Any, context: Mapping[str, Any]) -> Any:
    root = _get_root_func(env, code)
    ctx = Context(env, cast(dict[str, Any], context), None, {}, globals=env.globals)
    consume(root(ctx))
    return ctx.vars["result"]


def _render_compiled_template(env: Environment, code: Any, context: Mapping[str, Any]) -> str:
    root = _get_root_func(env, code)
    ctx = Context(env, cast(dict[str, Any], context), None, {}, globals=env.globals)
    return env.concat(root(ctx))
