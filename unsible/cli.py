#!/usr/bin/env python3
import argparse
import sys
import traceback
from dataclasses import replace
from pathlib import Path
from typing import Generator

from yaml import YAMLError

from unsible import builtin_rules
from unsible.ansible_config import AnsibleConfig
from unsible.config import DEFAULT_CONFIG, list_lints, load_config
from unsible.errors import (
    Diagnostic,
    Err,
    FileNote,
    YamlParseError,
    format_basic,
    format_github,
)
from unsible.fancy import format_fancy
from unsible.inventory import load_inventory_with_limit
from unsible.lints import get_active_lints
from unsible.marked_yaml import load_yaml_file
from unsible.plan_context import InventoryCache
from unsible.play import ImportEntry
from unsible.resolver import check_play_unused_vars
from unsible.rule import Severity
from unsible.task_def import BlockTaskDef, IncludeRoleDef, IncludeTasksDef, TaskDef
from unsible.validation_runner import (
    ParsedPlay,
    parse_playbook_plays,
    prepare_play,
    validate_play,
)


def existing_file(path: str) -> Path:
    p = Path(path)
    if not p.exists():
        raise argparse.ArgumentTypeError(f"File not found: {path}")
    return p


def print_task_tree(tasks: list[TaskDef], depth: int = 1) -> None:
    indent = "  " * depth
    for task in tasks:
        if isinstance(task, BlockTaskDef):
            print(f"{indent}[block] {task.name or ''}")
            print_task_tree(task.block_tasks, depth + 1)
        elif isinstance(task, IncludeTasksDef):
            label = "import_tasks" if task.is_import else "include_tasks"
            print(f"{indent}[{label}] {task.name or task.file}")
            print_task_tree(task.children, depth + 1)
        elif isinstance(task, IncludeRoleDef):
            print(f"{indent}[role] {task.name or task.role_name}")
            print_task_tree(task.children, depth + 1)
        else:
            print(f"{indent}{task.name or '(unnamed)'}")


def load_user_config(args):
    config = DEFAULT_CONFIG
    if args.config:
        try:
            config = load_config(args.config)
        except ValueError as e:
            print(f"Error: Invalid unsible config: {e}", file=sys.stderr)
            sys.exit(1)
    return config


def parse_and_lint_playbooks(playbook_paths, lints) -> Generator[ParsedPlay, None, None]:
    for pb in playbook_paths:
        try:
            _plays = parse_playbook_plays(pb, lints)
        except YamlParseError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)

        for play in _plays:
            yield play


def _select_formatter(fmt: str):
    if fmt == "github":
        return format_github
    if fmt == "basic":
        return format_basic
    return format_fancy


def _resolve_ansible_config(start_path: str) -> AnsibleConfig:
    return AnsibleConfig.from_playbook_dir(start_path)


def _with_import_context(diagnostic: Diagnostic, import_context: tuple[ImportEntry, ...]) -> Diagnostic:
    if not import_context:
        return diagnostic
    notes: list[FileNote | str] = []
    for entry in import_context:
        header = "imported from playbook"
        if entry.name:
            header = f"imported via '{entry.name}'"
        if entry.line is not None:
            notes.append(FileNote(header=header, file_path=entry.source_file, line_start=entry.line))
        else:
            notes.append(f"{header}: {entry.source_file}")
    return replace(diagnostic, notes=diagnostic.notes + tuple(notes))


def cmd_lint(args) -> None:
    config = load_user_config(args)
    lints = get_active_lints(config.disabled_lints)
    formatter = _select_formatter(args.format)
    seen = set()
    errors = 0
    warns = 0
    for play in parse_and_lint_playbooks(args.playbook, lints):
        for w in play.lint_warnings:
            w = config.promote_diagnostic(w)
            if w not in seen and config.should_show(w):
                seen.add(w)
                print(formatter(_with_import_context(w, play.play.import_context)))
                if w.severity is Severity.ERROR:
                    errors += 1
                else:
                    warns += 1

    if errors > 0 or (args.strict and warns):
        sys.exit(1)


def cmd_eval(args) -> None:
    config = load_user_config(args)
    lints = get_active_lints(config.disabled_lints)
    formatter = _select_formatter(args.format)
    quiet = args.quiet

    seen_diagnostics = set()
    success_count = 0
    failure_count = 0
    warning_count = 0
    plays = []
    for play in parse_and_lint_playbooks(args.playbook, lints):
        plays.append(play)
        for w in play.lint_warnings:
            w = config.promote_diagnostic(w)
            if w not in seen_diagnostics and config.should_show(w):
                seen_diagnostics.add(w)
                print(formatter(_with_import_context(w, play.play.import_context)), flush=True)
                if w.severity is Severity.ERROR:
                    failure_count += 1
                else:
                    warning_count += 1

    extra_vars = {}
    if args.extra_vars:
        for ev_file in args.extra_vars:
            try:
                loaded = load_yaml_file(ev_file)
                if not isinstance(loaded, dict):
                    print(
                        f"Error: Extra vars file must contain a YAML dictionary, got {type(loaded).__name__}: {ev_file}",
                        file=sys.stderr,
                    )
                    sys.exit(1)
                extra_vars.update(loaded)
            except YAMLError as e:
                print(f"Error: Invalid YAML in extra vars file {ev_file}: {e}", file=sys.stderr)
                sys.exit(1)

    ansible_cfg = _resolve_ansible_config(str(args.playbook[0].parent))

    try:
        inv = load_inventory_with_limit(args.inventory, limit=args.limit, hash_behaviour=ansible_cfg.hash_behaviour)
    except FileNotFoundError:
        print(f"Error: Inventory not found: {args.inventory}", file=sys.stderr)
        sys.exit(1)

    if args.limit and not inv.hosts:
        print(f"Error: Limit '{args.limit}' matched no hosts", file=sys.stderr)
        sys.exit(1)

    dead: set[str] = set()
    cache = InventoryCache()
    all_used_globally: set[str] = set()
    all_play_vars_globally: set[str] = set()
    all_role_default_keys: dict[str, frozenset[str]] = {}
    all_host_used: dict[str, set[str]] = {}

    for play in plays:
        prepared = prepare_play(play, inv, extra_vars)

        play_name = f"{play.play.name or '(unnamed)'}"
        play_desc = f"{play.play_idx + 1}/{play.total_plays}: {play_name}"
        if not quiet:
            print(f"\nPlay {play_desc}")

        if not prepared:
            host_patterns = ", ".join(str(h) for h in play.play.hosts)
            print(f"Play {play_name} matched 0 hosts (targeting: {host_patterns})")
            continue

        if not quiet:
            print(f"  Validating {prepared.task_count} task(s) for {prepared.host_count} host(s)")

        per_host_used: list[frozenset[str]] = []
        per_host_registered: list[frozenset[str]] = []
        for validation in validate_play(
            prepared,
            dead,
            lints=lints,
            cache=cache,
            check_mode=args.check,
            extra_vars=extra_vars,
            evaluate_branches=not args.strict_templates,
            safe_lookup_plugins=config.safe_lookup_plugins,
        ):
            if isinstance(validation.result, Exception):
                exc = validation.result
                print(f"  ✗ [{validation.host}] Unexpected error: {exc}", file=sys.stderr)
                print(f"\nTraceback for {validation.host}:", file=sys.stderr)
                traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
                print("", file=sys.stderr)
                failure_count += 1
            else:
                result = validation.result
                if isinstance(result, Err):
                    diag = config.promote_diagnostic(replace(result.error, host=validation.host))
                    if diag not in seen_diagnostics and config.should_show(diag):
                        seen_diagnostics.add(diag)
                        print(formatter(_with_import_context(diag, play.play.import_context)))
                        failure_count += 1
                else:
                    per_host_used.append(result.value.used_vars)
                    per_host_registered.append(result.value.registered_vars)
                    all_host_used.setdefault(validation.host, set()).update(result.value.used_vars)
                    for task in result.value.tasks:
                        success_count += 1
                    for w in result.value.warnings:
                        w = config.promote_diagnostic(w)
                        if w in seen_diagnostics:
                            continue
                        if not config.should_show(w):
                            continue
                        seen_diagnostics.add(w)
                        if w.rule is not builtin_rules.NOT_IMPLEMENTED:
                            if w.severity is Severity.ERROR:
                                failure_count += 1
                            else:
                                warning_count += 1
                            w_display = _with_import_context(replace(w, host=validation.host), play.play.import_context)
                            print(formatter(w_display))

        used_in_play = set().union(*per_host_used) if per_host_used else set()
        all_used_globally |= used_in_play
        play_vars = set(play.play.vars_over_defaults)
        all_play_vars_globally |= play_vars
        for role_name, keys in play.play.role_default_keys.items():
            unused = keys - used_in_play
            if role_name in all_role_default_keys:
                all_role_default_keys[role_name] &= unused
            else:
                all_role_default_keys[role_name] = unused
        if args.report_unused:
            unused_play_vars = play_vars - used_in_play
            if unused_play_vars:
                print(f"  [unused play vars] {sorted(unused_play_vars)}", file=sys.stderr)

        for w in check_play_unused_vars(
            prepared.parsed_tasks, prepared.play_handlers, per_host_used, per_host_registered
        ):
            w = config.promote_diagnostic(w)
            if w in seen_diagnostics or not config.should_show(w):
                continue
            seen_diagnostics.add(w)
            if w.severity is Severity.ERROR:
                failure_count += 1
            else:
                warning_count += 1
            print(formatter(_with_import_context(w, play.play.import_context)))

    if args.report_unused:
        never_used_play_vars = all_play_vars_globally - all_used_globally
        if never_used_play_vars:
            print(f"[never used in any play] {sorted(never_used_play_vars)}", file=sys.stderr)

        for role_name, unused in all_role_default_keys.items():
            if unused:
                print(f"[unused role defaults/{role_name}] {sorted(unused)}", file=sys.stderr)

        all_group_var_keys = {k for gv in inv.group_vars.values() for k in gv}
        unused_group_vars = all_group_var_keys - all_used_globally
        if unused_group_vars:
            print(f"[unused group_vars] {sorted(unused_group_vars)}", file=sys.stderr)

        for host, host_vars in inv.host_vars.items():
            unused = sorted(set(host_vars.keys()) - all_host_used.get(host, set()))
            if unused:
                print(f"[unused host_vars/{host}] {unused}", file=sys.stderr)

    if not quiet:
        print(f"\n{'=' * 60}")
        print(f"Summary: {success_count} succeeded, {failure_count} failed")
        print("=" * 60)

    if failure_count > 0 or (args.strict and warning_count > 0):
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="unsible",
        description="Unsible — opinionated Ansible linter and validator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--list-lints", action="store_true", default=False, help="List all available lint rules and exit"
    )

    subparsers = parser.add_subparsers(dest="command")

    lint_parser = subparsers.add_parser("lint", help="Lint playbooks (structure and rule checks)")
    lint_parser.add_argument("playbook", nargs="+", type=existing_file, help="Playbook YAML files to lint")
    lint_parser.add_argument(
        "--format", choices=["fancy", "basic", "github"], default="fancy", help="Output format (default: fancy)"
    )
    lint_parser.add_argument(
        "-c", "--config", metavar="FILE", type=existing_file, help="Path to Unsible configuration file"
    )
    lint_parser.add_argument("--strict", action="store_true", default=False, help="Treat warnings as errors")

    eval_parser = subparsers.add_parser("eval", help="Evaluate templates against inventory hosts")
    eval_parser.add_argument("playbook", nargs="+", type=existing_file, help="Playbook YAML files to evaluate")
    eval_parser.add_argument(
        "-i", "--inventory", default="inventory.ini", help="Inventory file or directory (default: inventory.ini)"
    )
    eval_parser.add_argument(
        "-e",
        "--extra-vars",
        metavar="FILE",
        type=existing_file,
        action="append",
        default=[],
        help="Load additional variables from YAML file (can be specified multiple times)",
    )
    eval_parser.add_argument("-q", "--quiet", action="store_true", default=False, help="Remove non-actionable output")
    eval_parser.add_argument("-l", "--limit", help="Limit to specific host or group pattern")
    eval_parser.add_argument("-C", "--check", action="store_true", default=False, help="Run with check_mode=True")
    eval_parser.add_argument(
        "--format", choices=["fancy", "basic", "github"], default="fancy", help="Output format (default: fancy)"
    )
    eval_parser.add_argument(
        "-c", "--config", metavar="FILE", type=existing_file, help="Path to Unsible configuration file"
    )
    eval_parser.add_argument(
        "--strict-templates",
        action="store_true",
        default=False,
        help="Require all template variables to be defined, even in untaken branches",
    )
    eval_parser.add_argument("--strict", action="store_true", default=False, help="Treat warnings as errors")
    eval_parser.add_argument(
        "--report-unused",
        action="store_true",
        default=False,
        help="Report unused group_vars, host_vars, and play vars",
    )

    args = parser.parse_args()

    if args.list_lints:
        for lint_id, description in list_lints():
            print(f"  {lint_id}: {description}")
        return

    if args.command == "lint":
        cmd_lint(args)
    elif args.command == "eval":
        cmd_eval(args)
    else:
        parser.print_help()


def cli():
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nInterrupted by user", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    cli()
