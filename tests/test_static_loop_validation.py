"""Tests for static loop variable validation"""

from tests.helpers import build_from_dicts, make_builder
from unsible.errors import Err, Ok


def test_static_loop_no_warning_for_loop_var(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {"host1": {}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {
            "name": "Task with static loop",
            "debug": {"msg": "Processing {{ item }}"},
            "loop": ["a", "b", "c"],
        },
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.warnings) == 0


def test_runtime_loop_produces_task_with_loop(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {"host1": {}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {"name": "Register result", "command": "echo test", "register": "result"},
        {
            "name": "Task with runtime loop",
            "debug": {"msg": "Processing {{ item }}"},
            "loop": "{{ result.stdout_lines }}",
        },
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 2
    assert plan.tasks[1].loop == "{{ result.stdout_lines }}"
    assert plan.tasks[1].loop_var == "item"


def test_include_tasks_with_static_loop_no_warnings(tmp_path):
    playbook_dir = str(tmp_path)

    included_file = tmp_path / "included.yaml"
    included_file.write_text("""
- name: Use loop var
  debug:
    msg: "Key type: {{ key_type }}"

- name: Inner loop
  debug:
    msg: "Key: {{ key_type }}, Item: {{ item }}"
  loop:
    - .pub
    - .key
""")

    host_vars = {"host1": {}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {
            "name": "Include with static loop",
            "include_tasks": "included.yaml",
            "loop": ["rsa", "ecdsa", "ed25519"],
            "loop_control": {"loop_var": "key_type"},
        }
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.warnings) == 0


def test_static_loop_with_when_clause(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {"host1": {}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {
            "name": "Task with static loop and when",
            "debug": {"msg": "Processing {{ item }}"},
            "loop": ["skip", "process", "skip"],
            "when": "item == 'process'",
        }
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.warnings) == 0


def test_mixed_static_and_runtime_vars_in_loop(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {"host1": {"static_var": "value"}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {"name": "Register result", "command": "echo test", "register": "result"},
        {
            "name": "Task with static loop and runtime var",
            "debug": {"msg": "Static: {{ static_var }}, Loop: {{ item }}, Runtime: {{ result.rc }}"},
            "loop": ["a", "b", "c"],
        },
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 4
    for task in plan.tasks[1:]:
        assert "{{ result.rc }}" in task.args.msg


def test_loop_with_static_false_when_skips_loop_evaluation(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {"host1": {}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {
            "name": "Task with undefined loop but when=false",
            "debug": {"msg": "{{ item }}"},
            "loop": ["{{ undefined_var }}", "{{ another_undefined }}"],
            "when": "33 == 2",  # Static false, doesn't reference item
        }
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 0
    assert len(plan.warnings) == 0  # No warnings about undefined vars


def test_loop_with_when_referencing_item_evaluates_loop(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {"host1": {}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {
            "name": "Task with when referencing item",
            "debug": {"msg": "{{ item }}"},
            "loop": [1, 2, 3],
            "when": "item > 1",  # References loop var, must evaluate per-iteration
        }
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    # Static loop is unrolled with when evaluated per-item:
    # item=1: 1 > 1 = False (skipped)
    # item=2: 2 > 1 = True (included)
    # item=3: 3 > 1 = True (included)
    assert len(plan.tasks) == 2
    assert plan.tasks[0].args.msg == 2
    assert plan.tasks[1].args.msg == 3


def test_loop_with_vars_referencing_item(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {"host1": {}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {
            "name": "Task with vars using loop var",
            "debug": {"msg": "{{ config }}"},
            "vars": {"config": "{{ item.value }}"},
            "loop": [{"key": "a", "value": 1}, {"key": "b", "value": 2}],
        }
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), f"Failed: {result.error}"
    plan = result.value
    assert len(plan.tasks) == 2
    assert plan.tasks[0].args.msg == 1
    assert plan.tasks[1].args.msg == 2


def test_with_dict_vars_referencing_item(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {"host1": {"my_dict": {"foo": "val1", "bar": "val2"}}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {
            "name": "Task with with_dict and vars",
            "debug": {"msg": "key={{ key_name }}, val={{ val }}"},
            "vars": {"key_name": "{{ item.key }}", "val": "{{ item.value }}"},
            "with_dict": "{{ my_dict }}",
        }
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), f"Failed: {result.error}"
    plan = result.value
    assert len(plan.tasks) == 2


def test_runtime_var_scope_isolation_between_loops(tmp_path):
    playbook_dir = str(tmp_path)

    # Create include file for the second loop
    include_file = tmp_path / "test.yml"
    include_file.write_text("---\n- debug:\n    msg: 'included'\n")

    host_vars = {"host1": {}}
    group_vars = {}
    groups = {"all": ["host1"]}

    tasks = [
        {
            "name": "Get runtime list",
            "command": "echo test",
            "register": "runtime_result",
        },
        {
            "name": "First loop - runtime dependent",
            "debug": {"msg": "{{ item }}"},
            "loop": "{{ runtime_result.stdout_lines }}",
        },
        {
            "name": "Second loop - static with include_tasks using item",
            "include_tasks": "{{ item }}",
            "loop": ["test.yml"],
        },
    ]

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), f"Failed: {result.error.message if isinstance(result, Err) else ''}"
    plan = result.value
    # First task: command
    # Second task: runtime loop produces 1 task with loop field
    # Third task: static loop unrolled to 1 include producing 1 debug task
    assert len(plan.tasks) == 3
    assert plan.tasks[0].module == "command"
    assert plan.tasks[1].module == "debug"
    assert plan.tasks[1].loop is not None
    assert plan.tasks[2].module == "include_tasks"
    assert plan.tasks[2].loop is None


def test_loop_var_shadows_static_var_warns_once(tmp_path):
    host_vars = {"host1": {"item": "already_defined"}}
    builder = make_builder("host1", host_vars, {}, str(tmp_path), {}, inventory_dir=".")
    result = build_from_dicts(
        builder,
        [{"debug": {"msg": "{{ item }}"}, "loop": ["a", "b", "c"]}],
    )
    assert isinstance(result, Ok)
    shadows = [w for w in result.value.warnings if "shadows" in w.message]
    assert len(shadows) == 1
    assert "'item'" in shadows[0].message


def test_loop_var_shadows_runtime_var_warns_once(tmp_path):
    host_vars = {"host1": {}}
    builder = make_builder("host1", host_vars, {}, str(tmp_path), {}, inventory_dir=".")
    result = build_from_dicts(
        builder,
        [
            {"command": "echo hi", "register": "item"},
            {"debug": {"msg": "{{ item }}"}, "loop": ["a", "b"]},
        ],
    )
    assert isinstance(result, Ok)
    shadows = [w for w in result.value.warnings if "shadows" in w.message]
    assert len(shadows) == 1


def test_loop_custom_var_shadows_warns(tmp_path):
    host_vars = {"host1": {"pkg": "nginx"}}
    builder = make_builder("host1", host_vars, {}, str(tmp_path), {}, inventory_dir=".")
    result = build_from_dicts(
        builder,
        [{"debug": {"msg": "{{ pkg }}"}, "loop": ["a", "b"], "loop_control": {"loop_var": "pkg"}}],
    )
    assert isinstance(result, Ok)
    shadows = [w for w in result.value.warnings if "shadows" in w.message]
    assert len(shadows) == 1
    assert "'pkg'" in shadows[0].message


def test_loop_var_no_shadow_no_warn(tmp_path):
    host_vars = {"host1": {"other_var": "value"}}
    builder = make_builder("host1", host_vars, {}, str(tmp_path), {}, inventory_dir=".")
    result = build_from_dicts(
        builder,
        [{"debug": {"msg": "{{ item }}"}, "loop": ["a", "b"]}],
    )
    assert isinstance(result, Ok)
    shadows = [w for w in result.value.warnings if "shadows" in w.message]
    assert len(shadows) == 0
