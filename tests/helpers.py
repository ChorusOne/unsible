from yaml import Mark

from unsible.errors import Result
from unsible.lib import AnsibleHostvarsProxy
from unsible.marked_yaml import MarkedDict, MarkedInt, MarkedStr
from unsible.plan_builder import PlanBuilder
from unsible.plan_context import (
    PlanContext,
    make_jinja_env,
)
from unsible.resolver import PlayResolver, check_play_unused_vars
from unsible.task_def import RawTask, parse_raw_tasks

_DUMMY_MARK = Mark("dummy mark", 0, 0, 0, None, 0)


def _mark_recursive(obj):
    if isinstance(obj, dict) and not isinstance(obj, MarkedDict):
        return MarkedDict(
            {_mark_recursive(k): _mark_recursive(v) for k, v in obj.items()},
            _DUMMY_MARK,
            _DUMMY_MARK,
            (),
        )
    if isinstance(obj, list):
        return [_mark_recursive(item) for item in obj]
    if isinstance(obj, str) and not isinstance(obj, MarkedStr):
        return MarkedStr(obj, _DUMMY_MARK, _DUMMY_MARK)
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, int) and not isinstance(obj, MarkedInt):
        return MarkedInt(obj, _DUMMY_MARK, obj)
    return obj


def _make_hostvars_proxy(host, host_vars):
    all_hosts = frozenset(host_vars.keys()) | {host}
    return AnsibleHostvarsProxy(all_hosts, lambda h: host_vars.get(h, {}))


def make_builder(
    host,
    host_vars={},
    group_vars={},
    playbook_dir=".",
    groups={},
    check_mode=False,
    extra_vars={},
    safe_lookup_plugins=frozenset(),
    lints=[],
    inventory_dir=".",
    hostvars=None,
    **kwargs,
):
    if hostvars is None:
        hostvars = _make_hostvars_proxy(host, host_vars)
    jinja_env = make_jinja_env(playbook_dir)
    return PlanBuilder(
        host,
        hostvars,
        group_vars,
        playbook_dir,
        groups,
        check_mode,
        extra_vars,
        safe_lookup_plugins,
        lints,
        inventory_dir,
        jinja_env,
        **kwargs,
    )


def make_context(
    host,
    host_vars={},
    group_vars={},
    playbook_dir=".",
    groups={},
    check_mode=False,
    warn=lambda *a: None,
    extra_vars={},
    safe_lookup_plugins=frozenset(),
    inventory_dir=".",
    hostvars=None,
):
    if hostvars is None:
        hostvars = _make_hostvars_proxy(host, host_vars)
    jinja_env = make_jinja_env(playbook_dir)
    return PlanContext(
        host,
        hostvars,
        group_vars,
        playbook_dir,
        groups,
        check_mode,
        warn,
        extra_vars,
        safe_lookup_plugins,
        inventory_dir,
        jinja_env,
    )


def build_from_dicts(builder: PlanBuilder, task_dicts: list[dict]) -> Result:
    source = builder.ctx.source_file or "(test)"
    raw_tasks = []
    for t in task_dicts:
        task_role = t.pop("_role", None)
        marked = _mark_recursive(t)
        raw_tasks.append(RawTask(marked, source, task_role))
    task_defs = parse_raw_tasks(raw_tasks)
    resolver = PlayResolver(builder.playbook_dir, builder.play_handlers, builder._lints)
    task_defs, resolver_diagnostics = resolver.resolve(task_defs)
    result = builder.build(task_defs)
    if hasattr(result, "value") and hasattr(result.value, "warnings"):
        unused_diags = check_play_unused_vars(
            task_defs, builder.play_handlers, [result.value.used_vars], [result.value.registered_vars]
        )
        result.value.warnings.extend(unused_diags)
        result.value.warnings.extend(resolver_diagnostics)
    return result
