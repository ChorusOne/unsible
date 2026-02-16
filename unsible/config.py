from __future__ import annotations

import importlib.util
import os
import sys
import tomllib
from dataclasses import dataclass, replace
from fnmatch import fnmatch
from typing import TYPE_CHECKING

from unsible import builtin_rules
from unsible.lints import LINT_REGISTRY
from unsible.rule import Rule, Severity

if TYPE_CHECKING:
    from unsible.errors import Diagnostic
    from unsible.warning_filter import WarningFilter


@dataclass(frozen=True, slots=True)
class LintOverride:
    ignore_files: list[str]
    promote_to_error: bool = False


@dataclass(frozen=True, slots=True)
class UnsibleConfig:
    safe_lookup_plugins: frozenset[str]
    disabled_lints: frozenset[str]
    overrides: dict[str, LintOverride]
    warning_filter: WarningFilter | None

    def promote_diagnostic(self, diagnostic: Diagnostic) -> Diagnostic:
        if diagnostic.severity is Severity.ERROR:
            return diagnostic

        rule_id = diagnostic.rule.id

        should_promote = False
        if rule_id in self.overrides and self.overrides[rule_id].promote_to_error:
            should_promote = True
        elif self.warning_filter is not None and self.warning_filter.should_promote_to_error(diagnostic):
            should_promote = True

        if should_promote:
            return replace(diagnostic, rule=replace(diagnostic.rule, severity=Severity.ERROR))

        return diagnostic

    def should_show(self, diagnostic: Diagnostic) -> bool:
        rule_id = diagnostic.rule.id

        if rule_id in self.disabled_lints:
            return False

        if rule_id in self.overrides:
            source_file = os.path.abspath(diagnostic.location.source_file)
            for pattern in self.overrides[rule_id].ignore_files:
                if fnmatch(source_file, pattern):
                    return False

        if self.warning_filter is not None:
            return self.warning_filter.should_show(diagnostic)

        return True


DEFAULT_CONFIG = UnsibleConfig(
    safe_lookup_plugins=frozenset(),
    disabled_lints=frozenset(),
    overrides={},
    warning_filter=None,
)


def load_config(path: str) -> UnsibleConfig:
    with open(path, "rb") as f:
        data = tomllib.load(f)

    safe_lookup_plugins = frozenset(data.get("safe_lookup_plugins", []))

    all_known_rules = set(LINT_REGISTRY) | {r.id for r in vars(builtin_rules).values() if isinstance(r, Rule)}

    disabled_lints: frozenset[str] = frozenset()
    if "disabled_lints" in data:
        raw_lints = data["disabled_lints"]
        unknown = set(raw_lints) - all_known_rules
        if unknown:
            raise ValueError(f"Unknown rule IDs in disabled_lints: {', '.join(sorted(unknown))}")
        disabled_lints = frozenset(raw_lints)

    overrides: dict[str, LintOverride] = {}
    if "overrides" in data:
        unknown_overrides = set(data["overrides"]) - all_known_rules
        if unknown_overrides:
            raise ValueError(f"Unknown lint IDs in overrides: {', '.join(sorted(unknown_overrides))}")
        config_dir = os.path.dirname(os.path.abspath(path))
        for lint_id, override_data in data["overrides"].items():
            raw_patterns = override_data.get("ignore_files", [])
            overrides[lint_id] = LintOverride(
                ignore_files=[
                    os.path.normpath(os.path.join(config_dir, p)) if not os.path.isabs(p) else p for p in raw_patterns
                ],
                promote_to_error=override_data.get("promote_to_error", False),
            )

    warning_filter: WarningFilter | None = None
    if "warning_filter" in data:
        warning_filter = _load_warning_filter(data["warning_filter"])

    return UnsibleConfig(
        safe_lookup_plugins=safe_lookup_plugins,
        disabled_lints=disabled_lints,
        overrides=overrides,
        warning_filter=warning_filter,
    )


def _load_warning_filter(filter_path: str) -> WarningFilter:
    if not os.path.exists(filter_path):
        raise ValueError(f"Could not load warning filter from: {filter_path}")
    spec = importlib.util.spec_from_file_location("_warning_filter", filter_path)
    if spec is None or spec.loader is None:
        raise ValueError(f"Could not load warning filter from: {filter_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_warning_filter"] = mod
    spec.loader.exec_module(mod)
    if not hasattr(mod, "create_filter"):
        raise ValueError(f"Warning filter module {filter_path} must define create_filter()")
    obj = mod.create_filter()
    if not callable(getattr(obj, "should_show", None)):
        raise ValueError(
            f"Warning filter from {filter_path}: create_filter() must return an object with a should_show(diagnostic) -> bool method"
        )
    if not callable(getattr(obj, "should_promote_to_error", None)):
        raise ValueError(
            f"Warning filter from {filter_path}: create_filter() must return an object with a should_promote_to_error(diagnostic) -> bool method"
        )
    return obj


def list_lints() -> list[tuple[str, str]]:
    from unsible.lints import (
        jinja_set,
        key_order,
        no_jinja_when,
        no_vars_access,
        risky_file_permissions,
        risky_octal,
    )

    rules: list[Rule] = [
        no_jinja_when.RULE,
        no_vars_access.RULE,
        risky_octal.RULE,
        risky_file_permissions.RULE,
        key_order.RULE,
        jinja_set.RULE,
    ]
    rules.extend(r for r in vars(builtin_rules).values() if isinstance(r, Rule))
    return [(r.id, r.description) for r in sorted(rules, key=lambda x: x.id)]
