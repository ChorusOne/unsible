import os

import pytest
import yaml

from unsible.play import parse_playbook


@pytest.fixture
def temp_dir(tmp_path):
    return str(tmp_path)


def create_role(temp_dir, role_name, tasks, meta=None):
    role_dir = os.path.join(temp_dir, "roles", role_name, "tasks")
    os.makedirs(role_dir, exist_ok=True)

    tasks_file = os.path.join(role_dir, "main.yaml")
    with open(tasks_file, "w") as f:
        yaml.dump(tasks, f)

    if meta:
        meta_dir = os.path.join(temp_dir, "roles", role_name, "meta")
        os.makedirs(meta_dir, exist_ok=True)
        with open(os.path.join(meta_dir, "main.yml"), "w") as f:
            yaml.dump(meta, f)


def create_playbook(temp_dir, content):
    playbook_path = os.path.join(temp_dir, "test.yaml")
    with open(playbook_path, "w") as f:
        yaml.dump(content, f)
    return playbook_path


def test_role_as_string_list(temp_dir):
    create_role(temp_dir, "web", [{"debug": {"msg": "web task 1"}}, {"debug": {"msg": "web task 2"}}])

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["web"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    tasks = plays[0].tasks

    assert len(tasks) == 1
    assert tasks[0].task_dict["include_role"]["name"] == "web"
    assert tasks[0].role == "web"


def test_role_with_metadata(temp_dir):
    create_role(temp_dir, "db", [{"debug": {"msg": "db task"}}])

    playbook = [{"name": "test", "hosts": "localhost", "roles": [{"name": "db", "when": 'env == "production"'}]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    tasks = plays[0].tasks

    assert len(tasks) == 1
    assert tasks[0].task_dict["include_role"]["name"] == "db"
    assert tasks[0].task_dict["when"] == 'env == "production"'


def test_multiple_roles_mixed_formats(temp_dir):
    create_role(temp_dir, "web", [{"debug": {"msg": "web"}}])
    create_role(temp_dir, "db", [{"debug": {"msg": "db"}}])

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["web", {"name": "db", "when": "True"}]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    tasks = plays[0].tasks

    assert len(tasks) == 2
    assert tasks[0].task_dict["include_role"]["name"] == "web"
    assert "when" not in tasks[0].task_dict
    assert tasks[1].task_dict["include_role"]["name"] == "db"
    assert tasks[1].task_dict["when"] == "True"


def test_role_metadata_preserved_on_include_role(temp_dir):
    create_role(temp_dir, "app", [{"debug": {"msg": "task1"}, "when": "False"}])

    playbook = [{"name": "test", "hosts": "localhost", "roles": [{"name": "app", "when": "True"}]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    tasks = plays[0].tasks

    assert tasks[0].task_dict["include_role"]["name"] == "app"
    assert tasks[0].task_dict["when"] == "True"


def test_roles_execute_before_tasks(temp_dir):
    create_role(temp_dir, "first", [{"debug": {"msg": "from role"}}])

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["first"], "tasks": [{"debug": {"msg": "from tasks"}}]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    tasks = plays[0].tasks

    assert len(tasks) == 2
    assert tasks[0].task_dict["include_role"]["name"] == "first"
    assert tasks[1].task_dict["debug"]["msg"] == "from tasks"


def test_role_defaults_are_loaded(temp_dir):
    create_role(temp_dir, "myapp", [{"debug": {"msg": "task"}}])

    defaults_dir = os.path.join(temp_dir, "roles", "myapp", "defaults")
    os.makedirs(defaults_dir, exist_ok=True)
    with open(os.path.join(defaults_dir, "main.yml"), "w") as f:
        yaml.dump({"app_port": 8080, "app_host": "localhost"}, f)

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["myapp"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    play_vars = plays[0].vars

    assert play_vars["app_port"] == 8080
    assert play_vars["app_host"] == "localhost"


def test_role_vars_override_defaults(temp_dir):
    create_role(temp_dir, "myapp", [{"debug": {"msg": "task"}}])

    defaults_dir = os.path.join(temp_dir, "roles", "myapp", "defaults")
    os.makedirs(defaults_dir, exist_ok=True)
    with open(os.path.join(defaults_dir, "main.yml"), "w") as f:
        yaml.dump({"app_port": 8080, "app_mode": "dev"}, f)

    vars_dir = os.path.join(temp_dir, "roles", "myapp", "vars")
    os.makedirs(vars_dir, exist_ok=True)
    with open(os.path.join(vars_dir, "main.yml"), "w") as f:
        yaml.dump({"app_port": 9090}, f)

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["myapp"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    play = plays[0]

    assert play.vars["app_port"] == 9090
    assert play.vars["app_mode"] == "dev"


def test_parse_multiple_plays(temp_dir):
    playbook = [
        {"name": "First play", "hosts": "all", "tasks": [{"debug": {"msg": "task 1"}}]},
        {
            "name": "Second play",
            "hosts": "localhost",
            "tasks": [{"debug": {"msg": "task 2"}}, {"debug": {"msg": "task 3"}}],
        },
    ]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)

    assert len(plays) == 2

    assert plays[0].name == "First play"
    assert plays[0].hosts == ["all"]
    assert len(plays[0].tasks) == 1
    assert plays[0].tasks[0].task_dict["debug"]["msg"] == "task 1"

    assert plays[1].name == "Second play"
    assert plays[1].hosts == ["localhost"]
    assert len(plays[1].tasks) == 2
    assert plays[1].tasks[0].task_dict["debug"]["msg"] == "task 2"
    assert plays[1].tasks[1].task_dict["debug"]["msg"] == "task 3"


def test_role_dependencies_resolved(temp_dir):
    create_role(temp_dir, "base", [{"debug": {"msg": "base task"}}])
    create_role(
        temp_dir,
        "app",
        [{"debug": {"msg": "app task"}}],
        meta={"dependencies": ["base"]},
    )

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["app"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    tasks = plays[0].tasks

    assert len(tasks) == 2
    assert tasks[0].task_dict["include_role"]["name"] == "base"
    assert tasks[1].task_dict["include_role"]["name"] == "app"


def test_role_dependencies_with_when_condition(temp_dir):
    create_role(temp_dir, "backup", [{"debug": {"msg": "backup task"}}])
    create_role(
        temp_dir,
        "app",
        [{"debug": {"msg": "app task"}}],
        meta={
            "dependencies": [
                {"role": "backup", "when": "backups is defined"},
            ]
        },
    )

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["app"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    tasks = plays[0].tasks

    assert len(tasks) == 2
    assert tasks[0].task_dict["include_role"]["name"] == "backup"
    assert tasks[0].task_dict["when"] == "backups is defined"
    assert tasks[1].task_dict["include_role"]["name"] == "app"


def test_role_dependencies_deduplication(temp_dir):
    create_role(temp_dir, "common", [{"debug": {"msg": "common"}}])
    create_role(
        temp_dir,
        "web",
        [{"debug": {"msg": "web"}}],
        meta={"dependencies": ["common"]},
    )
    create_role(
        temp_dir,
        "api",
        [{"debug": {"msg": "api"}}],
        meta={"dependencies": ["common"]},
    )

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["web", "api"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    tasks = plays[0].tasks

    assert len(tasks) == 3
    role_names = [t.task_dict["include_role"]["name"] for t in tasks]
    assert role_names == ["common", "web", "api"]


def test_role_dependencies_transitive(temp_dir):
    create_role(temp_dir, "level1", [{"debug": {"msg": "level1"}}])
    create_role(
        temp_dir,
        "level2",
        [{"debug": {"msg": "level2"}}],
        meta={"dependencies": ["level1"]},
    )
    create_role(
        temp_dir,
        "level3",
        [{"debug": {"msg": "level3"}}],
        meta={"dependencies": ["level2"]},
    )

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["level3"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    tasks = plays[0].tasks

    assert len(tasks) == 3
    role_names = [t.task_dict["include_role"]["name"] for t in tasks]
    assert role_names == ["level1", "level2", "level3"]


def test_role_dependencies_circular_detection(temp_dir):
    create_role(
        temp_dir,
        "role_a",
        [{"debug": {"msg": "a"}}],
        meta={"dependencies": ["role_b"]},
    )
    create_role(
        temp_dir,
        "role_b",
        [{"debug": {"msg": "b"}}],
        meta={"dependencies": ["role_a"]},
    )

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["role_a"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    with pytest.raises(ValueError, match="Circular role dependency detected"):
        parse_playbook(playbook_path)


def test_role_dependency_vars_loaded(temp_dir):
    create_role(temp_dir, "dep_role", [{"debug": {"msg": "dep"}}])

    defaults_dir = os.path.join(temp_dir, "roles", "dep_role", "defaults")
    os.makedirs(defaults_dir, exist_ok=True)
    with open(os.path.join(defaults_dir, "main.yml"), "w") as f:
        yaml.dump({"dep_port": 3000}, f)

    create_role(
        temp_dir,
        "main_role",
        [{"debug": {"msg": "main"}}],
        meta={"dependencies": ["dep_role"]},
    )

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["main_role"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1

    assert plays[0].vars["dep_port"] == 3000


def test_vars_files_override_role_defaults(temp_dir):
    create_role(temp_dir, "myservice", [{"debug": {"msg": "service task"}}])

    defaults_dir = os.path.join(temp_dir, "roles", "myservice", "defaults")
    os.makedirs(defaults_dir, exist_ok=True)
    with open(os.path.join(defaults_dir, "main.yml"), "w") as f:
        yaml.dump({"service_type": "default", "service_port": 8000}, f)

    vars_file_path = os.path.join(temp_dir, "custom_vars.yaml")
    with open(vars_file_path, "w") as f:
        yaml.dump({"service_type": "custom"}, f)

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["myservice"], "vars_files": ["custom_vars.yaml"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    play_vars = plays[0].vars

    assert play_vars["service_type"] == "custom"
    assert play_vars["service_port"] == 8000


def test_role_vars_override_vars_files(temp_dir):
    create_role(temp_dir, "myservice", [{"debug": {"msg": "service task"}}])

    defaults_dir = os.path.join(temp_dir, "roles", "myservice", "defaults")
    os.makedirs(defaults_dir, exist_ok=True)
    with open(os.path.join(defaults_dir, "main.yml"), "w") as f:
        yaml.dump({"service_type": "default", "service_port": 8000}, f)

    vars_dir = os.path.join(temp_dir, "roles", "myservice", "vars")
    os.makedirs(vars_dir, exist_ok=True)
    with open(os.path.join(vars_dir, "main.yml"), "w") as f:
        yaml.dump({"service_type": "production"}, f)

    vars_file_path = os.path.join(temp_dir, "custom_vars.yaml")
    with open(vars_file_path, "w") as f:
        yaml.dump({"service_type": "custom"}, f)

    playbook = [{"name": "test", "hosts": "localhost", "roles": ["myservice"], "vars_files": ["custom_vars.yaml"]}]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    play_vars = plays[0].vars

    assert play_vars["service_type"] == "production"
    assert play_vars["service_port"] == 8000


def test_play_vars_override_all(temp_dir):
    create_role(temp_dir, "myservice", [{"debug": {"msg": "service task"}}])

    defaults_dir = os.path.join(temp_dir, "roles", "myservice", "defaults")
    os.makedirs(defaults_dir, exist_ok=True)
    with open(os.path.join(defaults_dir, "main.yml"), "w") as f:
        yaml.dump({"service_type": "default"}, f)

    vars_dir = os.path.join(temp_dir, "roles", "myservice", "vars")
    os.makedirs(vars_dir, exist_ok=True)
    with open(os.path.join(vars_dir, "main.yml"), "w") as f:
        yaml.dump({"service_type": "production"}, f)

    vars_file_path = os.path.join(temp_dir, "custom_vars.yaml")
    with open(vars_file_path, "w") as f:
        yaml.dump({"service_type": "custom"}, f)

    playbook = [
        {
            "name": "test",
            "hosts": "localhost",
            "roles": ["myservice"],
            "vars_files": ["custom_vars.yaml"],
            "vars": {"service_type": "override"},
        }
    ]
    playbook_path = create_playbook(temp_dir, playbook)

    plays = parse_playbook(playbook_path)
    assert len(plays) == 1
    play_vars = plays[0].vars

    assert play_vars["service_type"] == "override"
