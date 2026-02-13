from pathlib import Path

import pytest
import yaml

from tests.helpers import build_from_dicts, make_builder
from unsible.errors import Err, Ok


@pytest.fixture
def temp_playbook_dir(tmp_path):
    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()
    return str(tmp_path)


@pytest.fixture
def builder(temp_playbook_dir):
    host_vars = {
        "localhost": {
            "http_port": 8080,
        }
    }
    group_vars = {"env": "production", "task_file": "common"}
    return make_builder("localhost", host_vars, group_vars, temp_playbook_dir, {}, False, {}, frozenset(), [], ".")


def write_task_file(playbook_dir, filename, tasks):
    tasks_dir = Path(playbook_dir) / "tasks"
    tasks_dir.mkdir(exist_ok=True)
    file_path = tasks_dir / filename
    with open(file_path, "w") as f:
        yaml.dump(tasks, f)


def test_basic_include_tasks(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "Task 1 from included file"}},
            {"debug": {"msg": "Task 2 from included file"}},
        ],
    )

    tasks = [
        {"debug": {"msg": "Before include"}},
        {"include_tasks": "tasks/common.yaml"},
        {"debug": {"msg": "After include"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "Before include"
    assert plan.tasks[1].module == "include_tasks"
    assert plan.tasks[1].args.file == "tasks/common.yaml"
    assert len(plan.tasks[1].args.tasks) == 2
    assert plan.tasks[1].args.tasks[0].args.msg == "Task 1 from included file"
    assert plan.tasks[1].args.tasks[1].args.msg == "Task 2 from included file"
    assert plan.tasks[2].args.msg == "After include"


def test_include_tasks_with_static_when_true(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "Included task"}},
        ],
    )

    tasks = [
        {"debug": {"msg": "Before"}},
        {"include_tasks": "tasks/common.yaml", "when": "env == 'production'"},
        {"debug": {"msg": "After"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "Before"
    assert plan.tasks[1].module == "include_tasks"
    assert plan.tasks[1].when is True
    assert len(plan.tasks[1].args.tasks) == 1
    assert plan.tasks[1].args.tasks[0].args.msg == "Included task"
    assert plan.tasks[2].args.msg == "After"


def test_include_tasks_with_static_when_false(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "Should not appear"}},
        ],
    )

    tasks = [
        {"debug": {"msg": "Before"}},
        {"include_tasks": "tasks/common.yaml", "when": "env == 'development'"},
        {"debug": {"msg": "After"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].args.msg == "Before"
    assert plan.tasks[1].args.msg == "After"


def test_include_tasks_with_runtime_when(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "Task"}},
        ],
    )

    tasks = [
        {"command": "echo test", "register": "result"},
        {"include_tasks": "tasks/common.yaml", "when": "result.rc == 0"},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[1].module == "include_tasks"
    assert plan.tasks[1].when.raw == "result.rc == 0"


def test_nested_include_tasks(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "Common task"}},
        ],
    )

    write_task_file(
        temp_playbook_dir,
        "nested.yaml",
        [
            {"debug": {"msg": "Nested task 1"}},
            {"include_tasks": "common.yaml"},
            {"debug": {"msg": "Nested task 2"}},
        ],
    )

    tasks = [
        {"debug": {"msg": "Top level"}},
        {"include_tasks": "tasks/nested.yaml"},
        {"debug": {"msg": "Done"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "Top level"
    assert plan.tasks[1].module == "include_tasks"
    nested_tasks = plan.tasks[1].args.tasks
    assert len(nested_tasks) == 3
    assert nested_tasks[0].args.msg == "Nested task 1"
    assert nested_tasks[1].module == "include_tasks"
    assert len(nested_tasks[1].args.tasks) == 1
    assert nested_tasks[1].args.tasks[0].args.msg == "Common task"
    assert nested_tasks[2].args.msg == "Nested task 2"
    assert plan.tasks[2].args.msg == "Done"


def test_include_tasks_with_templated_path(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "From templated path"}},
        ],
    )

    tasks = [
        {"debug": {"msg": "Before"}},
        {"include_tasks": "tasks/{{ task_file }}.yaml"},
        {"debug": {"msg": "After"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "Before"
    assert plan.tasks[1].module == "include_tasks"
    assert len(plan.tasks[1].args.tasks) == 1
    assert plan.tasks[1].args.tasks[0].args.msg == "From templated path"
    assert plan.tasks[2].args.msg == "After"


def test_include_tasks_with_runtime_path_fails(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "Task"}},
        ],
    )

    tasks = [
        {"command": "echo test", "register": "result"},
        {"include_tasks": "tasks/{{ result.stdout }}.yaml"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "runtime-dependent file path not supported" in result.error.message


def test_include_tasks_with_dict_args(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "Task"}},
        ],
    )

    tasks = [
        {"include_tasks": {"file": "tasks/common.yaml"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "include_tasks"
    assert len(plan.tasks[0].args.tasks) == 1
    assert plan.tasks[0].args.tasks[0].args.msg == "Task"


def test_include_tasks_file_not_found(builder, temp_playbook_dir):
    tasks = [
        {"include_tasks": "tasks/nonexistent.yaml"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert any("Could not find include file" in w.message for w in result.value.warnings)


def test_include_tasks_preserves_register(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"command": "echo test", "register": "included_result"},
        ],
    )

    tasks = [
        {"include_tasks": "tasks/common.yaml"},
        {"debug": {"msg": "{{ included_result.stdout }}"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].module == "include_tasks"
    assert plan.tasks[0].args.tasks[0].register == "included_result"
    assert plan.tasks[1].args.msg == "{{ included_result.stdout }}"


def test_include_tasks_with_loops_in_included_file(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "Item: {{ item }}"}, "loop": [1, 2, 3]},
        ],
    )

    tasks = [
        {"debug": {"msg": "Before"}},
        {"include_tasks": "tasks/common.yaml"},
        {"debug": {"msg": "After"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "Before"
    assert plan.tasks[1].module == "include_tasks"
    # The loop in the included file is unrolled to 3 tasks
    assert len(plan.tasks[1].args.tasks) == 3
    assert plan.tasks[1].args.tasks[0].args.msg == "Item: 1"
    assert plan.tasks[1].args.tasks[1].args.msg == "Item: 2"
    assert plan.tasks[1].args.tasks[2].args.msg == "Item: 3"
    assert plan.tasks[2].args.msg == "After"


def test_include_tasks_searches_playbook_dir(builder, temp_playbook_dir):
    file_path = Path(temp_playbook_dir) / "direct.yaml"
    with open(file_path, "w") as f:
        yaml.dump([{"debug": {"msg": "Direct in playbook dir"}}], f)

    tasks = [
        {"include_tasks": "direct.yaml"},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "include_tasks"
    assert plan.tasks[0].args.tasks[0].args.msg == "Direct in playbook dir"


def test_include_tasks_empty_file(builder, temp_playbook_dir):
    write_task_file(temp_playbook_dir, "empty.yaml", [])

    tasks = [
        {"debug": {"msg": "Before"}},
        {"include_tasks": "tasks/empty.yaml"},
        {"debug": {"msg": "After"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "Before"
    assert plan.tasks[1].module == "include_tasks"
    assert len(plan.tasks[1].args.tasks) == 0
    assert plan.tasks[2].args.msg == "After"


def test_nested_include_with_conditional(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "inner.yaml",
        [
            {"debug": {"msg": "Inner task"}},
        ],
    )

    write_task_file(
        temp_playbook_dir,
        "outer.yaml",
        [
            {"debug": {"msg": "Outer before"}},
            {"include_tasks": "inner.yaml", "when": "env == 'production'"},
            {"debug": {"msg": "Outer after"}},
        ],
    )

    tasks = [
        {"include_tasks": "tasks/outer.yaml"},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    outer_tasks = plan.tasks[0].args.tasks
    assert len(outer_tasks) == 3
    assert outer_tasks[0].args.msg == "Outer before"
    assert outer_tasks[1].module == "include_tasks"
    assert outer_tasks[1].when is True
    assert outer_tasks[1].args.tasks[0].args.msg == "Inner task"
    assert outer_tasks[2].args.msg == "Outer after"


def test_nested_include_with_false_conditional(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "inner.yaml",
        [
            {"debug": {"msg": "Should not appear"}},
        ],
    )

    write_task_file(
        temp_playbook_dir,
        "outer.yaml",
        [
            {"debug": {"msg": "Outer before"}},
            {"include_tasks": "inner.yaml", "when": "env == 'development'"},
            {"debug": {"msg": "Outer after"}},
        ],
    )

    tasks = [
        {"include_tasks": "tasks/outer.yaml"},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    outer_tasks = plan.tasks[0].args.tasks
    assert len(outer_tasks) == 2
    assert outer_tasks[0].args.msg == "Outer before"
    assert outer_tasks[1].args.msg == "Outer after"


def test_include_tasks_from_role_context(builder, temp_playbook_dir):
    role_dir = Path(temp_playbook_dir) / "roles" / "test_role" / "tasks"
    role_dir.mkdir(parents=True)

    with open(role_dir / "included.yaml", "w") as f:
        yaml.dump([{"debug": {"msg": "From role"}}], f)

    tasks = [
        {"include_tasks": "included.yaml", "_role": "test_role"},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "include_tasks"
    assert plan.tasks[0].args.tasks[0].args.msg == "From role"


def test_include_tasks_with_loop(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "common.yaml",
        [
            {"debug": {"msg": "Task for {{ item }}"}},
        ],
    )

    tasks = [
        {"include_tasks": "tasks/common.yaml", "loop": [1, 2, 3]},
    ]

    plan = build_from_dicts(builder, tasks).value

    # Static loop is unrolled: 3 include_tasks, each with item substituted
    assert len(plan.tasks) == 3
    for i, task in enumerate(plan.tasks):
        assert task.module == "include_tasks"
        assert task.args.tasks[0].args.msg == f"Task for {i + 1}"


def test_include_tasks_with_loop_in_path(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "file1.yaml",
        [
            {"debug": {"msg": "Task from file1"}},
        ],
    )
    write_task_file(
        temp_playbook_dir,
        "file2.yaml",
        [
            {"debug": {"msg": "Task from file2"}},
        ],
    )

    tasks = [
        {
            "include_tasks": "tasks/{{ item }}.yaml",
            "loop": ["file1", "file2"],
        },
    ]

    plan = build_from_dicts(builder, tasks).value

    # Static loop is unrolled: 2 include_tasks, each with its own file's tasks
    assert len(plan.tasks) == 2
    assert plan.tasks[0].module == "include_tasks"
    assert plan.tasks[0].args.tasks[0].args.msg == "Task from file1"
    assert plan.tasks[1].module == "include_tasks"
    assert plan.tasks[1].args.tasks[0].args.msg == "Task from file2"


def test_include_tasks_with_loop_and_when_file_exists(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "exists.yaml",
        [
            {"debug": {"msg": "This file exists"}},
        ],
    )

    tasks = [
        {
            "include_tasks": "tasks/{{ item }}.yaml",
            "when": "lookup('file_exists', './tasks/' ~ item ~ '.yaml')",
            "loop": ["exists", "missing"],
        },
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "include_tasks"
    assert len(plan.tasks[0].args.tasks) == 1
    assert plan.tasks[0].args.tasks[0].args.msg == "This file exists"


def test_include_tasks_with_loop_var_in_path_and_content(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "web.yaml",
        [
            {"debug": {"msg": "Setting up web server"}},
            {"debug": {"msg": "Type: {{ item }}"}},
        ],
    )
    write_task_file(
        temp_playbook_dir,
        "db.yaml",
        [
            {"debug": {"msg": "Setting up database"}},
            {"debug": {"msg": "Type: {{ item }}"}},
        ],
    )

    tasks = [
        {
            "include_tasks": "tasks/{{ item }}.yaml",
            "loop": ["web", "db"],
        },
    ]

    plan = build_from_dicts(builder, tasks).value

    # Static loop is unrolled: 2 include_tasks, each with item substituted everywhere
    assert len(plan.tasks) == 2
    # First include_tasks: web.yaml with item="web"
    assert plan.tasks[0].module == "include_tasks"
    assert len(plan.tasks[0].args.tasks) == 2
    assert plan.tasks[0].args.tasks[0].args.msg == "Setting up web server"
    assert plan.tasks[0].args.tasks[1].args.msg == "Type: web"
    # Second include_tasks: db.yaml with item="db"
    assert plan.tasks[1].module == "include_tasks"
    assert len(plan.tasks[1].args.tasks) == 2
    assert plan.tasks[1].args.tasks[0].args.msg == "Setting up database"
    assert plan.tasks[1].args.tasks[1].args.msg == "Type: db"


def test_include_tasks_with_custom_loop_var_in_path(builder, temp_playbook_dir):
    write_task_file(
        temp_playbook_dir,
        "alpha.yaml",
        [
            {"debug": {"msg": "Alpha tasks"}},
        ],
    )
    write_task_file(
        temp_playbook_dir,
        "beta.yaml",
        [
            {"debug": {"msg": "Beta tasks"}},
        ],
    )

    tasks = [
        {
            "include_tasks": "tasks/{{ filename }}.yaml",
            "loop": ["alpha", "beta"],
            "loop_control": {"loop_var": "filename"},
        },
    ]

    plan = build_from_dicts(builder, tasks).value

    # Static loop is unrolled: 2 include_tasks
    assert len(plan.tasks) == 2
    assert plan.tasks[0].module == "include_tasks"
    assert plan.tasks[0].args.tasks[0].args.msg == "Alpha tasks"
    assert plan.tasks[1].module == "include_tasks"
    assert plan.tasks[1].args.tasks[0].args.msg == "Beta tasks"


def test_include_tasks_loop_with_mixed_var_path(temp_playbook_dir):
    host_vars = {"localhost": {"node_type": "primary", "service": "app1"}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, temp_playbook_dir, {}, False, {}, frozenset(), [], ".")

    write_task_file(temp_playbook_dir, "primary.yaml", [{"debug": {"msg": "Primary setup"}}])

    write_task_file(temp_playbook_dir, "app1_main.yaml", [{"debug": {"msg": "App1 main tasks"}}])

    write_task_file(temp_playbook_dir, "app1_primary.yaml", [{"debug": {"msg": "App1 primary specific tasks"}}])

    tasks = [
        {
            "name": "include all node_type and service specific tasks",
            "include_tasks": "tasks/{{ item }}",
            "loop": ["{{ node_type }}.yaml", "{{ service }}_main.yaml", "{{ service }}_{{ node_type }}.yaml"],
        },
    ]

    plan = build_from_dicts(builder, tasks).value

    # Static loop is unrolled: 3 include_tasks (one for each evaluated loop item)
    assert len(plan.tasks) == 3
    assert plan.tasks[0].module == "include_tasks"
    assert plan.tasks[0].args.tasks[0].args.msg == "Primary setup"
    assert plan.tasks[1].module == "include_tasks"
    assert plan.tasks[1].args.tasks[0].args.msg == "App1 main tasks"
    assert plan.tasks[2].module == "include_tasks"
    assert plan.tasks[2].args.tasks[0].args.msg == "App1 primary specific tasks"


def test_file_exists_lookup_resolves_relative_to_role(tmp_path):
    playbook_dir = str(tmp_path)

    role_base = tmp_path / "roles" / "myrole"
    (role_base / "tasks").mkdir(parents=True)
    (role_base / "templates" / "mychain").mkdir(parents=True)

    (role_base / "templates" / "mychain" / "compose.yml.j2").write_text("content")

    yaml.dump(
        [{"debug": {"msg": "included task"}}],
        open(role_base / "tasks" / "docker.yml", "w"),
    )

    yaml.dump(
        [
            {
                "include_tasks": "docker.yml",
                "when": "lookup('file_exists', 'templates/mychain/compose.yml.j2')",
            },
        ],
        open(role_base / "tasks" / "main.yml", "w"),
    )

    builder = make_builder("localhost", {}, {}, playbook_dir)
    tasks = [{"include_role": {"name": "myrole"}}]
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "include_tasks"
    assert plan.tasks[0].args.tasks[0].args.msg == "included task"
