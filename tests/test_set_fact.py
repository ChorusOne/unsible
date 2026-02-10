from tests.helpers import build_from_dicts
from unsible.plan_builder import PlanBuilder


def test_set_fact_basic():
    tasks = [{"set_fact": {"my_var": "hello"}}, {"debug": {"msg": "{{ my_var }}"}}]

    builder = PlanBuilder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].module == "set_fact"
    assert plan.tasks[1].module == "debug"
    # Static set_fact values are now evaluated at plan time
    assert plan.tasks[1].args.msg == "hello"


def test_set_fact_in_block():
    tasks = [{"block": [{"set_fact": {"block_var": "value1"}}, {"debug": {"msg": "{{ block_var }}"}}]}]

    builder = PlanBuilder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    block_task = plan.tasks[0]
    assert block_task.module == "block"
    assert len(block_task.args.tasks) == 2


def test_set_fact_with_register_variable():
    tasks = [
        {"command": {"argv": ["echo", "test"]}, "register": "result"},
        {"set_fact": {"processed": "{{ result.stdout }}"}},
    ]

    builder = PlanBuilder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[1].module == "set_fact"
    assert plan.tasks[1].args.facts["processed"] == "{{ result.stdout }}"


def test_set_fact_multiple_vars():
    tasks = [{"set_fact": {"var1": "value1", "var2": "value2"}}, {"debug": {"msg": "{{ var1 }} and {{ var2 }}"}}]

    builder = PlanBuilder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].module == "set_fact"
    assert "var1" in plan.tasks[0].args.facts
    assert "var2" in plan.tasks[0].args.facts


def test_set_fact_nested_in_block():
    tasks = [
        {"stat": {"path": "/tmp/test"}, "register": "stat_result"},
        {
            "when": "not stat_result.stat.exists",
            "block": [{"set_fact": {"inner_var": "created"}}, {"debug": {"msg": "{{ inner_var }}"}}],
        },
    ]

    builder = PlanBuilder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    block_task = plan.tasks[1]
    assert block_task.module == "block"
    assert len(block_task.args.tasks) == 2


def test_set_fact_in_include_tasks(tmp_path):
    tasks_file = tmp_path / "subtasks.yaml"
    tasks_file.write_text("""
- set_fact:
    included_var: 'from_include'

- debug:
    msg: '{{ included_var }}'
""")

    tasks = [{"include_tasks": str(tasks_file)}]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1


def test_set_fact_chained():
    tasks = [
        {"set_fact": {"first": "hello"}},
        {"set_fact": {"second": "{{ first }} world"}},
        {"debug": {"msg": "{{ second }}"}},
    ]

    builder = PlanBuilder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].module == "set_fact"
    assert plan.tasks[1].module == "set_fact"
    # Static set_fact values are evaluated, so second evaluates using accumulated first
    assert plan.tasks[1].args.facts["second"] == "hello world"
    assert plan.tasks[2].args.msg == "hello world"


def test_set_fact_with_list_from_template():
    tasks = [{"set_fact": {"my_list": "{{ ['all', 'ops'] | list }}"}}]

    builder = PlanBuilder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    set_fact_task = plan.tasks[0]
    assert set_fact_task.module == "set_fact"

    # The list should be preserved as an actual list, not stringified
    assert set_fact_task.args.facts["my_list"] == ["all", "ops"]
