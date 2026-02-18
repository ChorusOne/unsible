from collections.abc import Mapping

import pytest

from tests.helpers import build_from_dicts, make_builder, make_context
from unsible.errors import Err, Ok
from unsible.lib import AnsibleUndefined
from unsible.partial_evaluation import RuntimeTemplate, Unresolved


@pytest.fixture
def builder():
    return make_builder(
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
    return make_context(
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
    builder = make_builder(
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
    builder = make_builder(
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
    builder = make_builder(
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


def test_unrelated_mutation_doesnt_affect_resolution():
    ctx = _make_ctx(group_vars={"a": "{{ b }}", "b": "hello", "c": "world"})

    ctx1 = ctx.build_context()
    assert ctx1["a"] == "hello"

    ctx.register_static_var_global("c", "changed")

    ctx2 = ctx.build_context()
    assert ctx2["a"] == "hello"
    assert ctx2["c"] == "changed"


def test_late_binding_with_include_vars(tmp_path, builder):
    vars_file = tmp_path / "extra.yaml"
    vars_file.write_text("b: from_file\n")

    builder_with_gv = make_builder(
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
    assert "role_path" in ctx2
    ctx.pop_scope()
    ctx3 = ctx.build_context()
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
    assert isinstance(result["peers_from_lookup"], RuntimeTemplate)
    assert result["peers_from_lookup"].raw == "{{ lookup('custom_plugin', 'arg') }}"
    assert isinstance(result["all_peers"], RuntimeTemplate)
    assert result["all_peers"].raw == "{{ peers_from_lookup + peers_static }}"


def test_vars_proxy_resolves_static_key():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={"my_uid": "1001"},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": '{{ vars["my_uid"] }}'}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[0].args.msg == "1001"


def test_vars_proxy_resolves_computed_key():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={
            "network": "testnet",
            "avalanche_testnet_uid": "5000",
        },
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": '{{ vars["avalanche_" + network + "_uid"] }}'}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[0].args.msg == "5000"


def test_vars_proxy_resolves_template_values():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={"base": "hello", "derived": "{{ base }}_world"},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": '{{ vars["derived"] }}'}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[0].args.msg == "hello_world"


def test_vars_proxy_tracks_scope_changes():
    ctx = _make_ctx(group_vars={"val": "outer"})

    result1 = ctx.build_context()
    assert result1["vars"]["val"] == "outer"

    ctx.push_scope(vars={"val": "inner"})
    result2 = ctx.build_context()
    assert result2["vars"]["val"] == "inner"

    ctx.pop_scope()
    result3 = ctx.build_context()
    assert result3["vars"]["val"] == "outer"


def test_vars_proxy_missing_key_returns_undefined():
    ctx = _make_ctx(group_vars={"network": "testnet"})

    result = ctx.build_context()
    val = result["vars"]["ansible_ens4"]
    assert isinstance(val, AnsibleUndefined)


def test_vars_proxy_missing_computed_key_does_not_crash():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={"iface": "ens3"},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": '{{ vars["ansible_" + iface] }}'}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)


def test_vars_proxy_is_defined_check_works():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={"iface": "ens3"},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "has it"},
            "when": 'vars["ansible_" + iface] is defined',
        },
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), result
    plan = result.value
    assert len(plan.tasks) == 0


def test_vars_proxy_is_defined_check_true_when_exists():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={"iface": "ens3", "ansible_ens3": {"ipv4": {"address": "10.0.0.1"}}},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "has it"},
            "when": 'vars["ansible_" + iface] is defined',
        },
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), result
    plan = result.value
    assert len(plan.tasks) == 1


def test_nested_dict_with_missing_var_is_effectively_unresolved():
    ctx = _make_ctx(
        group_vars={
            "config": {
                "host": "localhost",
                "port": "{{ undefined_port }}",
            },
        }
    )

    result = ctx.build_context()
    resolved = result["config"]
    assert isinstance(resolved, Mapping)
    assert resolved["host"] == "localhost"
    assert isinstance(resolved["port"], Unresolved)
    assert result.is_effectively_unresolved("config")


def test_nested_dict_missing_var_is_not_defined_evaluates():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={
            "config": {
                "host": "localhost",
                "port": "{{ undefined_port }}",
            },
        },
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "config not defined"},
            "when": "config is not defined",
        },
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), result
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].args.msg == "config not defined"


def test_nested_dict_type_error_emits_diagnostic():
    ctx = _make_ctx(
        group_vars={
            "prefix": "http://",
            "ports": [8080, 9090],
            "config": {
                "endpoint": "{{ prefix + ports }}",
            },
        }
    )

    result = ctx.build_context()
    resolved = result["config"]
    assert isinstance(resolved, Mapping)
    assert isinstance(resolved["endpoint"], Unresolved)

    endpoint = resolved["endpoint"]
    assert "endpoint" in endpoint.var
    assert "prefix + ports" in endpoint.template
    assert isinstance(endpoint.render_error, TypeError)


def test_nested_dict_valid_field_access_works_despite_sibling_error():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={
            "prefix": "http://",
            "ports": [8080, 9090],
            "config": {
                "host": "localhost",
                "endpoint": "{{ prefix + ports }}",
            },
        },
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": "{{ config.host }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), result
    plan = result.value
    assert plan.tasks[0].args.msg == "localhost"


def test_resolve_nested_runtime_dep_returns_runtime_template():
    ctx = _make_ctx(
        group_vars={
            "base": "{{ lookup('custom', 'arg') }}",
            "config": {
                "val": "{{ base }}",
            },
        }
    )

    result = ctx.build_context()
    assert isinstance(result["base"], RuntimeTemplate)
    resolved = result["config"]
    assert isinstance(resolved, Mapping)
    assert isinstance(resolved["val"], RuntimeTemplate)


def test_dynamic_getitem_field_access_validated():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={
            "iface": "ens3",
            "ansible_ens3": {"ipv4": {"address": "10.0.0.1"}},
        },
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": '{{ vars["ansible_" + iface].ipv4.address }}'}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), result
    plan = result.value
    assert plan.tasks[0].args.msg == "10.0.0.1"


def test_dynamic_getitem_invalid_field_detected():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={
            "iface": "ens3",
            "ansible_ens3": {"ipv4": {"address": "10.0.0.1"}},
        },
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": '{{ vars["ansible_" + iface].ipv4.gateway }}'}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err)
    assert "gateway" in result.error.message


def test_dynamic_getitem_unreachable_branch_skips_validation():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={
            "iface": "ens3",
            "ansible_ens3": {"ipv4": {"address": "10.0.0.1"}},
        },
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": '{{ false and vars["ansible_" + iface].ipv4.gateway }}'}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), result


def test_dynamic_getitem_with_prefix_invalid_field_detected():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={
            "k": "a",
            "mydict": {"a": {"x": 1}},
        },
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"debug": {"msg": "{{ vars.mydict[k].y }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err)
    assert "Invalid field access" in result.error.message
    assert "y" in result.error.message
