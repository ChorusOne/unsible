import os
from dataclasses import dataclass
from typing import Generator, Iterator

from unsible.errors import Diagnostic, Err, Ok
from unsible.inventory import (
    Inventory,
    _merge_vars,
    get_host_groups,
    get_merged_host_vars,
    match_host_pattern,
)
from unsible.lints import LintFn
from unsible.plan_builder import ExecutionPlan, PlanBuilder
from unsible.plan_context import InventoryCache
from unsible.play import Play, load_role_group_defaults, parse_playbook
from unsible.resolver import PlayResolver
from unsible.task_def import (
    HandlerTaskDef,
    TaskDef,
    parse_handlers,
    parse_tasks,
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
    host_vars: dict[str, dict]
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


def parse_playbook_plays(playbook_path: str, lints: list[LintFn]) -> Generator[ParsedPlay, None, None]:
    if not os.path.exists(playbook_path):
        raise FileNotFoundError(f"Playbook not found: {playbook_path}")

    plays = parse_playbook(playbook_path)
    playbook_dir = os.path.dirname(os.path.abspath(playbook_path))
    playbook_filename = os.path.basename(playbook_path)

    for play_idx, play in enumerate(plays):
        task_defs = parse_tasks(play.tasks, playbook_filename)
        play_handlers = parse_handlers(play.handlers, playbook_filename) if play.handlers else []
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
        per_host_play_vars = play.play.vars

        if play.play.roles:
            host_groups = [g for g in get_host_groups(inv, host) if g != "all"]
            if host_groups:
                group_defaults: dict = {}
                for role_name in play.play.roles:
                    gd = load_role_group_defaults(role_name, play.playbook_dir, host_groups, hb)
                    group_defaults = _merge_vars(group_defaults, gd, hb)

                if group_defaults:
                    per_host_defaults = _merge_vars(play.play.role_defaults, group_defaults, hb)
                    per_host_play_vars = _merge_vars(per_host_defaults, play.play.vars_over_defaults, hb)

        host_vars[host] = get_merged_host_vars(inv, host, per_host_play_vars, play.playbook_dir)

    combined_group_vars = {**inv.group_vars.get("all", {}), **play.play.vars}

    return PreparedPlay(
        play_idx=play.play_idx,
        total_plays=play.total_plays,
        name=play.play.name,
        task_count=len(play.parsed_tasks),
        host_count=len(play_hosts),
        play_hosts=play_hosts,
        host_vars=host_vars,
        combined_group_vars=combined_group_vars,
        parsed_tasks=play.parsed_tasks,
        play_handlers=play.play_handlers,
        playbook_dir=play.playbook_dir,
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
            play.host_vars,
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
            shared_var_deps=cache.get_merged_deps(host, play.host_vars),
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
