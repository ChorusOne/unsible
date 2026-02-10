from tests.helpers import build_from_dicts
from unsible.plan_builder import PlanBuilder


def test_set_fact_chain_in_block():
    host_vars = {}
    group_vars = {}

    tasks = [
        {
            "name": "Block with chained set_facts",
            "block": [
                {"name": "First set_fact", "set_fact": {"first_var": "hello"}},
                {"name": "Second set_fact using first", "set_fact": {"second_var": "{{ first_var }}_world"}},
            ],
        }
    ]

    builder = PlanBuilder("host1", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    block_task = plan.tasks[0]
    assert block_task.module == "block"
    assert len(block_task.args.tasks) == 2


def test_set_fact_chain_in_block_via_include_tasks(tmp_path):
    inventory = ["host1"]
    host_vars = {}
    group_vars = {}

    # Create included file with block containing chained set_facts
    included_file = tmp_path / "included.yml"
    included_file.write_text("""---
- name: Block with chained set_facts
  block:
    - name: First set_fact
      set_fact:
        first_var: 'hello'

    - name: Second set_fact using first
      set_fact:
        second_var: '{{ first_var }}_world'
""")

    tasks = [{"name": "Include tasks with block", "include_tasks": "included.yml"}]

    builder = PlanBuilder("host1", host_vars, group_vars, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    include_task = plan.tasks[0]
    assert include_task.module == "include_tasks"
    assert len(include_task.args.tasks) == 1

    block_task = include_task.args.tasks[0]
    assert block_task.module == "block"
    assert len(block_task.args.tasks) == 2


def test_stat_nested_field_access():
    inventory = ["host1"]
    host_vars = {}
    group_vars = {}

    tasks = [
        {"name": "Check if file exists", "stat": {"path": "/tmp/test"}, "register": "stat_result"},
        {"name": "Use nested stat field", "debug": {"msg": "File exists"}, "when": "stat_result.stat.exists"},
    ]

    builder = PlanBuilder("host1", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].register == "stat_result"
    assert plan.tasks[1].when == "stat_result.stat.exists"
