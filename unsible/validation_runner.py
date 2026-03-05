import os
from dataclasses import dataclass
from typing import Generator, Iterator

from unsible import builtin_rules
from unsible.errors import Diagnostic, Err, Ok, TaskLocation
from unsible.inventory import (
    Inventory,
    _merge_vars,
    get_host_groups,
    get_merged_host_vars,
    match_host_pattern,
)
from unsible.lib import AnsibleHostvarsProxy
from unsible.lints import LintFn
from unsible.marked_yaml import MarkedStr
from unsible.plan_builder import ExecutionPlan, PlanBuilder
from unsible.plan_context import InventoryCache, load_filter_plugins
from unsible.play import Play, load_role_group_defaults, parse_playbook
from unsible.resolver import PlayResolver
from unsible.task_def import (
    HandlerTaskDef,
    TaskDef,
    parse_raw_handlers,
    parse_raw_tasks,
)


@dataclass(frozen=True, slots=True)
class ParsedPlay:
    play_idx: int
    total_plays: int
    play: Play
    parsed_tasks: list[TaskDef]
    play_handlers: list[HandlerTaskDef]
    lint_warnings: list[Diagnostic]
    playbook_dir: str
    playbook_filename: str


@dataclass(frozen=True, slots=True)
class PreparedPlay:
    play_idx: int
    total_plays: int
    name: str | None
    task_count: int
    host_count: int
    play_hosts: set[str]
    hostvars: AnsibleHostvarsProxy
    combined_group_vars: dict
    parsed_tasks: list[TaskDef]
    play_handlers: list[HandlerTaskDef]
    playbook_dir: str
    groups: dict[str, list[str]]
    inventory_dir: str


@dataclass(frozen=True, slots=True)
class HostValidationResult:
    host: str
    result: Ok[ExecutionPlan] | Err | Exception
    groups: dict[str, list[str]]


def _validate_play_vars_files(play: Play, playbook_dir: str, playbook_filename: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []

    for vars_file in play.vars_files:
        vars_file_str = str(vars_file)
        vars_file_path = os.path.join(playbook_dir, vars_file_str)

        if not os.path.exists(vars_file_path):
            line_num = None
            if isinstance(vars_file, MarkedStr) and vars_file.mark:
                line_num = vars_file.mark.line

            location = TaskLocation(
                source_file=playbook_filename,
                task_module="play",
                task_name=play.name or "unnamed play",
                line_start=line_num,
                line_end=line_num,
            )

            diagnostic = Diagnostic(
                message=f"Variables file not found: {vars_file_str}",
                rule=builtin_rules.FILE_NOT_FOUND,
                location=location,
            )
            diagnostics.append(diagnostic)

    return diagnostics


def parse_playbook_plays(playbook_path: str, lints: list[LintFn]) -> Generator[ParsedPlay, None, None]:
    if not os.path.exists(playbook_path):
        raise FileNotFoundError(f"Playbook not found: {playbook_path}")

    plays = parse_playbook(playbook_path)
    playbook_dir = os.path.dirname(os.path.abspath(playbook_path))
    playbook_filename = os.path.basename(playbook_path)

    load_filter_plugins(playbook_dir)

    for play_idx, play in enumerate(plays):
        vars_files_diagnostics = _validate_play_vars_files(play, playbook_dir, os.path.abspath(playbook_path))

        if vars_files_diagnostics:
            pp = ParsedPlay(
                play_idx=play_idx,
                total_plays=len(plays),
                play=play,
                parsed_tasks=[],
                play_handlers=[],
                lint_warnings=vars_files_diagnostics,
                playbook_dir=playbook_dir,
                playbook_filename=os.path.abspath(playbook_path),
            )
            yield pp
            return

        task_defs = parse_raw_tasks(play.tasks)
        play_handlers = parse_raw_handlers(play.handlers) if play.handlers else []
        resolver = PlayResolver(playbook_dir, play_handlers, lints)
        task_defs, lint_warnings = resolver.resolve(task_defs)
        pp = ParsedPlay(
            play_idx=play_idx,
            total_plays=len(plays),
            play=play,
            parsed_tasks=task_defs,
            play_handlers=play_handlers,
            lint_warnings=lint_warnings,
            playbook_dir=playbook_dir,
            playbook_filename=playbook_filename,
        )
        yield pp


def prepare_play(play: ParsedPlay, inv: Inventory, extra_vars: dict = {}) -> PreparedPlay | None:
    from unsible.partial_evaluation import JINJA_ENV, _render_template

    play_hosts = set()
    for pattern in play.play.hosts:
        if isinstance(pattern, str) and "{{" in pattern:
            pattern = _render_template(JINJA_ENV, pattern, extra_vars)
        play_hosts.update(match_host_pattern(pattern, inv))
    play_hosts &= set(inv.hosts)

    if not play_hosts:
        return None

    host_vars = {}
    hb = inv.hash_behaviour
    for host in play_hosts:
        per_host_defaults = play.play.role_defaults

        if play.play.roles:
            host_groups = [g for g in get_host_groups(inv, host) if g != "all"]
            if host_groups:
                group_defaults: dict = {}
                for role_name in play.play.roles:
                    gd = load_role_group_defaults(role_name, play.playbook_dir, host_groups, hb)
                    group_defaults = _merge_vars(group_defaults, gd, hb)

                if group_defaults:
                    per_host_defaults = _merge_vars(play.play.role_defaults, group_defaults, hb)

        host_vars[host] = get_merged_host_vars(
            inv,
            host,
            role_defaults=per_host_defaults,
            play_vars=play.play.vars_over_defaults,
            playbook_dir=play.playbook_dir,
        )

    combined_group_vars = {**inv.group_vars.get("all", {}), **play.play.vars}

    playbook_dir = play.playbook_dir

    def resolve_hostvars(hostname: str) -> dict:
        if hostname in host_vars:
            return {**host_vars[hostname], **extra_vars}
        return {**get_merged_host_vars(inv, hostname, playbook_dir=playbook_dir), **extra_vars}

    hostvars = AnsibleHostvarsProxy(frozenset(inv.hosts), resolve_hostvars)

    return PreparedPlay(
        play_idx=play.play_idx,
        total_plays=play.total_plays,
        name=play.play.name,
        task_count=len(play.parsed_tasks),
        host_count=len(play_hosts),
        play_hosts=play_hosts,
        hostvars=hostvars,
        combined_group_vars=combined_group_vars,
        parsed_tasks=play.parsed_tasks,
        play_handlers=play.play_handlers,
        playbook_dir=playbook_dir,
        groups=inv.groups,
        inventory_dir=inv.inventory_dir,
    )


def validate_play(
    play: PreparedPlay,
    dead: set[str],
    lints: list[LintFn],
    cache: InventoryCache,
    check_mode: bool = False,
    extra_vars: dict = {},
    evaluate_branches: bool = True,
    safe_lookup_plugins: frozenset[str] = frozenset(),
) -> Iterator[HostValidationResult]:
    live_hosts = play.play_hosts - dead
    for host in live_hosts:
        builder = PlanBuilder(
            host,
            play.hostvars,
            play.combined_group_vars,
            play.playbook_dir,
            play.groups,
            check_mode,
            extra_vars=extra_vars,
            safe_lookup_plugins=safe_lookup_plugins,
            lints=lints,
            evaluate_branches=evaluate_branches,
            play_handlers=play.play_handlers,
            inventory_dir=play.inventory_dir,
            jinja_env=cache.get_jinja_env(play.playbook_dir),
        )
        try:
            result = builder.build(play.parsed_tasks)
        except Exception as e:
            yield HostValidationResult(host=host, result=e, groups=play.groups)
            dead.add(host)
            continue

        yield HostValidationResult(host=host, result=result, groups=play.groups)

        if isinstance(result, Err):
            dead.add(host)
