from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from minijinja import Environment

from unsible.jinja_compat import (
    eval_expression,
    render_template_str,
)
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
    def expression_source(self) -> str | None:
        from unsible.partial_evaluation import _get_expression_source

        return _get_expression_source(self.raw, self.is_expression)

    @property
    def template_source(self) -> str:
        from unsible.partial_evaluation import _get_template_source

        return _get_template_source(self.raw, self.is_expression)

    @staticmethod
    def from_string(raw: MarkedStr | str, is_expression: bool = False) -> "AnalyzedValue":
        from unsible.partial_evaluation import analyze_template

        analysis = analyze_template(raw, is_expression)
        return AnalyzedValue(raw=raw, analysis=analysis, is_expression=is_expression)


def _eval_compiled_expression(env: Environment, expression_source: str, context: Mapping[str, Any]) -> Any:
    return eval_expression(env, expression_source, context)


def _render_compiled_template(env: Environment, template_source: str, context: Mapping[str, Any]) -> str:
    return render_template_str(env, template_source, context)
