import pytest

from tests.helpers import build_from_dicts
from unsible.errors import Err, Ok, format_basic
from unsible.plan_builder import PlanBuilder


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


def test_static_set_fact_accumulates(builder):
    tasks = [
        {"set_fact": {"base_path": "/etc/config"}},
        {"debug": {"msg": "{{ base_path }}/app"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[1].args.msg == "/etc/config/app"


def test_chained_static_set_facts(builder):
    tasks = [
        {"set_fact": {"a": "first"}},
        {"set_fact": {"b": "{{ a }}_second"}},
        {"set_fact": {"c": "{{ b }}_third"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[1].args.facts["b"] == "first_second"
    assert plan.tasks[2].args.facts["c"] == "first_second_third"


def test_runtime_set_fact_not_accumulated(builder):
    tasks = [
        {"command": "echo test", "register": "result"},
        {"set_fact": {"value": "{{ result.stdout }}"}},
        {"debug": {"msg": "{{ value }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert "{{" in plan.tasks[1].args.facts["value"]
    assert "{{" in plan.tasks[2].args.msg


def test_mixed_static_runtime_set_fact_not_accumulated(builder):
    tasks = [
        {"command": "echo test", "register": "result"},
        {"set_fact": {"static_var": "static_value", "runtime_var": "{{ result.stdout }}"}},
        {"debug": {"msg": "{{ static_var }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert "{{" in plan.tasks[2].args.msg


def test_set_fact_with_when_false_not_accumulated(builder):
    tasks = [
        {"set_fact": {"value": "test"}, "when": False},
        {"debug": {"msg": "{{ value }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    # Plan fails because 'value' is never defined (set_fact was skipped)
    assert isinstance(result, Err)
    assert "value" in format_basic(result.error, "localhost")


def test_set_fact_with_filters(builder):
    tasks = [
        {"set_fact": {"env": "prod"}},
        {"set_fact": {"upper_env": "{{ env | upper }}"}},
        {"debug": {"msg": "{{ upper_env }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[1].args.facts["upper_env"] == "PROD"
    assert plan.tasks[2].args.msg == "PROD"


def test_set_fact_with_host_vars(builder):
    builder_with_vars = PlanBuilder(
        host="localhost",
        host_vars={"localhost": {"env": "prod"}},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {"set_fact": {"config_env": "{{ env }}"}},
        {"debug": {"msg": "{{ config_env }}"}},
    ]
    result = build_from_dicts(builder_with_vars, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[0].args.facts["config_env"] == "prod"
    assert plan.tasks[1].args.msg == "prod"


def test_multiple_static_facts_in_one_task(builder):
    tasks = [
        {
            "set_fact": {
                "base_path": "/etc/myapp",
                "port": 8080,
            }
        },
        {
            "set_fact": {
                "config_path": "{{ base_path }}/config",
                "url": "http://localhost:{{ port }}",
            }
        },
        {"debug": {"msg": "Config: {{ config_path }}, URL: {{ url }}"}},
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[1].args.facts["config_path"] == "/etc/myapp/config"
    assert plan.tasks[1].args.facts["url"] == "http://localhost:8080"
    assert plan.tasks[2].args.msg == "Config: /etc/myapp/config, URL: http://localhost:8080"


def test_set_fact_with_block_vars(builder):
    tasks = [
        {
            "block": [
                {"set_fact": {"inner_var": "{{ block_var }}"}},
                {"debug": {"msg": "{{ inner_var }}"}},
            ],
            "vars": {"block_var": "block_value"},
        }
    ]
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    block_task = plan.tasks[0]
    assert block_task.args.tasks[0].args.facts["inner_var"] == "block_value"
    assert block_task.args.tasks[1].args.msg == "block_value"


def test_static_rejectattr_selectattr_without_list(builder):
    host_vars = {}
    group_vars = {
        "tokens": [
            {"ansible_group": "group1", "name": "token1"},
            {"ansible_group": "group1", "name": None},
            {"ansible_group": "group2", "name": "token2"},
            {"ansible_group": "group1", "name": "token3"},
        ],
        "group_names": ["group1"],
    }

    builder = PlanBuilder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "set_fact": {
                "filtered_tokens": "{{ tokens | rejectattr('name', 'none') | selectattr('ansible_group', 'in', group_names) }}"
            }
        },
        {"debug": {"msg": "{{ filtered_tokens }}"}},
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), f"Build failed: {result.error if isinstance(result, Err) else ''}"
    plan = result.value

    set_fact_task = plan.tasks[0]
    assert set_fact_task.module == "set_fact"
    filtered = set_fact_task.args.facts["filtered_tokens"]
    assert isinstance(filtered, list), f"Expected list, got {type(filtered)}: {filtered}"
    assert len(filtered) == 2
    assert filtered[0]["name"] == "token1"
    assert filtered[1]["name"] == "token3"

    debug_task = plan.tasks[1]
    assert debug_task.module == "debug"
    assert isinstance(debug_task.args.msg, list)
    assert len(debug_task.args.msg) == 2


def test_runtime_rejectattr_selectattr_stays_template(builder):
    host_vars = {}
    group_vars = {"group_names": ["group1"]}

    builder = PlanBuilder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"command": "cat tokens.json", "register": "tokens_output"},
        {
            "set_fact": {
                "filtered_tokens": "{{ tokens_output.stdout | rejectattr('name', 'none') | selectattr('ansible_group', 'in', group_names) }}"
            }
        },
        {"debug": {"msg": "{{ filtered_tokens }}"}},
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value

    set_fact_task = plan.tasks[1]
    assert set_fact_task.module == "set_fact"
    assert isinstance(set_fact_task.args.facts["filtered_tokens"], str)
    assert "{{" in set_fact_task.args.facts["filtered_tokens"]

    debug_task = plan.tasks[2]
    assert debug_task.module == "debug"
    assert isinstance(debug_task.args.msg, str)
    assert "{{" in debug_task.args.msg
