from pathlib import Path

import pytest
import yaml

from tests.helpers import build_from_dicts, make_builder
from unsible.errors import Ok


@pytest.fixture
def temp_playbook_dir(tmp_path):
    roles_dir = tmp_path / "roles"
    roles_dir.mkdir()
    return str(tmp_path)


def create_role(playbook_dir, role_name, tasks, meta=None, defaults=None, vars_data=None):
    role_base = Path(playbook_dir) / "roles" / role_name
    tasks_dir = role_base / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)

    with open(tasks_dir / "main.yml", "w") as f:
        yaml.dump(tasks, f)

    if meta:
        meta_dir = role_base / "meta"
        meta_dir.mkdir(exist_ok=True)
        with open(meta_dir / "main.yml", "w") as f:
            yaml.dump(meta, f)

    if defaults:
        defaults_dir = role_base / "defaults"
        defaults_dir.mkdir(exist_ok=True)
        with open(defaults_dir / "main.yml", "w") as f:
            yaml.dump(defaults, f)

    if vars_data:
        vars_dir = role_base / "vars"
        vars_dir.mkdir(exist_ok=True)
        with open(vars_dir / "main.yml", "w") as f:
            yaml.dump(vars_data, f)


@pytest.fixture
def builder(temp_playbook_dir):
    host_vars = {"localhost": {"http_port": 8080}}
    group_vars = {"env": "production"}
    return make_builder("localhost", host_vars, group_vars, temp_playbook_dir, {}, False, {}, frozenset(), [], ".")


def test_include_role_flattens_tasks(builder, temp_playbook_dir):
    create_role(
        temp_playbook_dir,
        "myrole",
        [
            {"debug": {"msg": "Task 1 from role"}},
            {"debug": {"msg": "Task 2 from role"}},
        ],
    )

    tasks = [
        {"include_role": {"name": "myrole"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].args.msg == "Task 1 from role"
    assert plan.tasks[1].args.msg == "Task 2 from role"
    assert plan.tasks[0].role == "myrole"
    assert plan.tasks[1].role == "myrole"


def test_include_role_with_when_skips_all_tasks(builder, temp_playbook_dir):
    create_role(temp_playbook_dir, "skipped_role", [{"debug": {"msg": "skipped"}}])

    tasks = [{"include_role": {"name": "skipped_role"}, "when": "env == 'staging'"}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 0


def test_include_role_sets_role_context(builder, temp_playbook_dir):
    create_role(temp_playbook_dir, "context_role", [{"debug": {"msg": "context task"}}])

    tasks = [{"include_role": {"name": "context_role"}}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    assert plan.tasks[0].role == "context_role"


def test_include_role_nested_in_other_tasks(builder, temp_playbook_dir):
    create_role(temp_playbook_dir, "nested_role", [{"debug": {"msg": "from nested role"}}])

    tasks = [
        {"debug": {"msg": "before"}},
        {"include_role": {"name": "nested_role"}},
        {"debug": {"msg": "after"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "before"
    assert plan.tasks[1].args.msg == "from nested role"
    assert plan.tasks[1].role == "nested_role"
    assert plan.tasks[2].args.msg == "after"


def test_include_role_with_tasks_from(temp_playbook_dir):
    role_base = Path(temp_playbook_dir) / "roles" / "multi_tasks"
    tasks_dir = role_base / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)

    with open(tasks_dir / "main.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "main task"}}], f)
    with open(tasks_dir / "install.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "install task"}}], f)

    builder = make_builder("localhost", {}, {}, temp_playbook_dir, {}, False, {}, frozenset(), [], ".")

    tasks = [{"include_role": {"name": "multi_tasks", "tasks_from": "install"}}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    assert plan.tasks[0].args.msg == "install task"


def test_include_role_file_not_found(builder, temp_playbook_dir):
    tasks = [{"include_role": {"name": "nonexistent_role"}}]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 0
    assert any("not found" in w.message.lower() for w in result.value.warnings)


def test_role_defaults_used_vars_tracking(temp_playbook_dir):
    create_role(
        temp_playbook_dir,
        "tracked_role",
        tasks=[{"debug": {"msg": "{{ role_used_var }}"}}],
        defaults={"role_used_var": "hello", "role_unused_var": "world"},
    )

    # Simulate what prepare_play does: role defaults get merged into group_vars
    # before PlanBuilder runs
    role_defaults = {"role_used_var": "hello", "role_unused_var": "world"}
    builder = make_builder("localhost", {}, role_defaults, temp_playbook_dir, {}, False, {}, frozenset(), [], ".")

    tasks = [{"include_role": {"name": "tracked_role"}}]
    plan = build_from_dicts(builder, tasks).value

    assert "role_used_var" in plan.used_vars
    assert "role_unused_var" not in plan.used_vars


def test_include_role_multiple_tasks_flattened(builder, temp_playbook_dir):
    create_role(
        temp_playbook_dir,
        "role_a",
        [
            {"debug": {"msg": "A1"}},
            {"debug": {"msg": "A2"}},
        ],
    )
    create_role(
        temp_playbook_dir,
        "role_b",
        [
            {"debug": {"msg": "B1"}},
        ],
    )

    tasks = [
        {"include_role": {"name": "role_a"}},
        {"include_role": {"name": "role_b"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "A1"
    assert plan.tasks[1].args.msg == "A2"
    assert plan.tasks[2].args.msg == "B1"
