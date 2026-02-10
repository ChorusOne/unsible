import pytest

from tests.helpers import build_from_dicts
from unsible.errors import Err, Ok
from unsible.plan_builder import PlanBuilder
from unsible.plan_context import PlanContext


@pytest.fixture
def builder():
    return PlanBuilder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )


def _make_ctx(group_vars=None, host_vars=None, extra_vars=None):
    return PlanContext(
        host="testhost",
        host_vars=host_vars or {},
        group_vars=group_vars or {},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        warn=lambda msg, cat, td: None,
        extra_vars=extra_vars or {},
        safe_lookup_plugins=frozenset(),
        inventory_dir=".",
    )


def test_late_binding_set_fact_updates_group_var_template():
    builder = PlanBuilder(
        host="localhost",
        host_vars={},
        group_vars={"a": "{{ b }}", "b": "initial"},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"set_fact": {"b": "updated"}},
        {"debug": {"msg": "{{ a }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[1].args.msg == "updated"


def test_late_binding_multiple_updates():
    builder = PlanBuilder(
        host="localhost",
        host_vars={},
        group_vars={"a": "{{ b }}", "b": "initial"},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"set_fact": {"b": 5}},
        {"debug": {"msg": "{{ a }}"}},
        {"set_fact": {"b": 6}},
        {"debug": {"msg": "{{ a }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[1].args.msg == 5
    assert plan.tasks[3].args.msg == 6


def test_cascading_invalidation_through_chain():
    builder = PlanBuilder(
        host="localhost",
        host_vars={},
        group_vars={"a": "{{ b }}", "b": "{{ c }}", "c": "original"},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": "{{ a }}"}},
        {"set_fact": {"c": "changed"}},
        {"debug": {"msg": "{{ a }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[0].args.msg == "original"
    assert plan.tasks[2].args.msg == "changed"


def test_cache_hit_when_no_mutation():
    ctx = _make_ctx(group_vars={"a": "{{ b }}", "b": "hello"})

    ctx1 = ctx.build_context()
    assert ctx1["a"] == "hello"

    ctx2 = ctx.build_context()
    assert ctx2["a"] == "hello"


def test_nested_structure_cache_invalidation():
    ctx = _make_ctx(
        group_vars={
            "config": {"port": "{{ http_port }}"},
            "http_port": "8080",
        }
    )

    ctx1 = ctx.build_context()
    assert ctx1["config"]["port"] == "8080"

    ctx.register_static_var_global("http_port", "9090")

    ctx2 = ctx.build_context()
    assert ctx2["config"]["port"] == "9090"


def test_nested_structure_cache_hit_when_no_mutation():
    ctx = _make_ctx(
        group_vars={
            "config": {"port": "{{ http_port }}"},
            "http_port": "8080",
        }
    )

    ctx1 = ctx.build_context()
    assert ctx1["config"]["port"] == "8080"

    ctx2 = ctx.build_context()
    assert ctx2["config"]["port"] == "8080"


def test_scope_push_invalidates_cache():
    ctx = _make_ctx(group_vars={"a": "{{ b }}", "b": "outer"})

    ctx1 = ctx.build_context()
    assert ctx1["a"] == "outer"

    ctx.push_scope(vars={"b": "inner"})
    ctx2 = ctx.build_context()
    assert ctx2["a"] == "inner"

    ctx.pop_scope()
    ctx3 = ctx.build_context()
    assert ctx3["a"] == "outer"


def test_unrelated_mutation_doesnt_invalidate():
    ctx = _make_ctx(group_vars={"a": "{{ b }}", "b": "hello", "c": "world"})

    ctx.build_context()
    gen_after_first = ctx._mutation_gen
    cached_a = ctx._var_cache.get("a")
    assert cached_a is not None

    ctx.register_static_var_global("c", "changed")
    ctx.build_context()

    cached_a_after = ctx._var_cache.get("a")
    assert cached_a_after is not None
    assert cached_a_after[0] == "hello"


def test_late_binding_with_include_vars(tmp_path, builder):
    vars_file = tmp_path / "extra.yaml"
    vars_file.write_text("b: from_file\n")

    builder_with_gv = PlanBuilder(
        host="localhost",
        host_vars={},
        group_vars={"a": "{{ b }}", "b": "initial"},
        playbook_dir=str(tmp_path),
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": "{{ a }}"}},
        {"include_vars": {"file": "extra.yaml"}},
        {"debug": {"msg": "{{ a }}"}},
    ]
    result = build_from_dicts(builder_with_gv, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[0].args.msg == "initial"
    assert plan.tasks[2].args.msg == "from_file"


def test_context_cache_returns_same_dict():
    ctx = _make_ctx(group_vars={"a": "{{ b }}", "b": "hello"})

    ctx1 = ctx.build_context()
    ctx2 = ctx.build_context()
    assert ctx1 is ctx2


def test_context_cache_invalidated_by_scope():
    ctx = _make_ctx(group_vars={"x": "value"})

    ctx1 = ctx.build_context()
    ctx.push_scope(role="myrole")
    ctx2 = ctx.build_context()
    assert ctx1 is not ctx2
    assert "role_path" in ctx2
    ctx.pop_scope()
    ctx3 = ctx.build_context()
    assert ctx2 is not ctx3
    assert "role_path" not in ctx3


def test_transitive_runtime_dep_not_evaluated():
    ctx = _make_ctx(
        group_vars={
            "peers_from_lookup": "{{ lookup('custom_plugin', 'arg') }}",
            "peers_static": ["peer1", "peer2"],
            "all_peers": "{{ peers_from_lookup + peers_static }}",
        }
    )

    result = ctx.build_context()
    assert result["peers_static"] == ["peer1", "peer2"]
    assert result["peers_from_lookup"] == "{{ lookup('custom_plugin', 'arg') }}"
    assert result["all_peers"] == "{{ peers_from_lookup + peers_static }}"
