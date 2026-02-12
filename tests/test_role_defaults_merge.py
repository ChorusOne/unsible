import yaml

from unsible.inventory import Inventory
from unsible.play import parse_playbook
from unsible.validation_runner import ParsedPlay, prepare_play


def test_role_defaults_deep_merge_with_host_vars(tmp_path):
    role_dir = tmp_path / "roles" / "myapp"
    role_dir.mkdir(parents=True)

    (role_dir / "defaults").mkdir()
    with open(role_dir / "defaults" / "main.yml", "w") as f:
        yaml.dump(
            {
                "app": {
                    "binary_base_path": "/opt",
                    "data_dir": "/var/lib/app",
                }
            },
            f,
        )

    (role_dir / "tasks").mkdir()
    with open(role_dir / "tasks" / "main.yml", "w") as f:
        yaml.dump(
            [
                {
                    "debug": {
                        "msg": "Binary: {{ app.binary_base_path }}, Ports: {{ app.ports.http }}, Data: {{ app.data_dir }}"
                    }
                }
            ],
            f,
        )

    with open(tmp_path / "ansible.cfg", "w") as f:
        f.write("[defaults]\nhash_behaviour = merge\n")

    playbook_path = tmp_path / "playbook.yml"
    with open(playbook_path, "w") as f:
        yaml.dump(
            [
                {
                    "name": "Test deep merge",
                    "hosts": "localhost",
                    "roles": ["myapp"],
                    "vars": {
                        "app": {
                            "ports": {"http": 8080, "https": 8443},
                            "version": "1.0",
                        }
                    },
                }
            ],
            f,
        )

    plays = parse_playbook(str(playbook_path))

    assert len(plays) == 1
    play_vars = plays[0].vars

    assert "app" in play_vars
    assert "binary_base_path" in play_vars["app"]
    assert "data_dir" in play_vars["app"]
    assert "ports" in play_vars["app"]
    assert "version" in play_vars["app"]

    assert play_vars["app"]["binary_base_path"] == "/opt"
    assert play_vars["app"]["data_dir"] == "/var/lib/app"
    assert play_vars["app"]["ports"]["http"] == 8080
    assert play_vars["app"]["ports"]["https"] == 8443
    assert play_vars["app"]["version"] == "1.0"


def test_role_defaults_replace_without_merge(tmp_path):
    role_dir = tmp_path / "roles" / "myapp"
    role_dir.mkdir(parents=True)

    (role_dir / "defaults").mkdir()
    with open(role_dir / "defaults" / "main.yml", "w") as f:
        yaml.dump({"app": {"binary_base_path": "/opt"}}, f)

    (role_dir / "tasks").mkdir()
    with open(role_dir / "tasks" / "main.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "test"}}], f)

    playbook_path = tmp_path / "playbook.yml"
    with open(playbook_path, "w") as f:
        yaml.dump(
            [
                {
                    "name": "Test replace",
                    "hosts": "localhost",
                    "roles": ["myapp"],
                    "vars": {"app": {"ports": {"http": 8080}}},
                }
            ],
            f,
        )

    plays = parse_playbook(str(playbook_path))

    assert len(plays) == 1
    play_vars = plays[0].vars

    assert "app" in play_vars
    assert "ports" in play_vars["app"]
    assert "binary_base_path" not in play_vars["app"]


def test_role_defaults_main_directory(tmp_path):
    role_dir = tmp_path / "roles" / "myapp"
    (role_dir / "defaults" / "main").mkdir(parents=True)
    (role_dir / "tasks").mkdir(parents=True)

    with open(role_dir / "defaults" / "main" / "routes.yaml", "w") as f:
        yaml.dump({"port": 443, "domain": "example.com"}, f)

    with open(role_dir / "defaults" / "main" / "settings.yml", "w") as f:
        yaml.dump({"debug": True, "log_level": "info"}, f)

    with open(role_dir / "tasks" / "main.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "test"}}], f)

    playbook_path = tmp_path / "playbook.yml"
    with open(playbook_path, "w") as f:
        yaml.dump([{"name": "Test", "hosts": "all", "roles": ["myapp"]}], f)

    plays = parse_playbook(str(playbook_path))
    assert len(plays) == 1

    play_vars = plays[0].vars
    assert play_vars["port"] == 443
    assert play_vars["domain"] == "example.com"
    assert play_vars["debug"] is True
    assert play_vars["log_level"] == "info"


def test_role_defaults_main_directory_deep_merge(tmp_path):
    role_dir = tmp_path / "roles" / "myapp"
    (role_dir / "defaults" / "main").mkdir(parents=True)
    (role_dir / "tasks").mkdir(parents=True)

    with open(role_dir / "defaults" / "main" / "a.yml", "w") as f:
        yaml.dump({"myapp": {"db": {"host": "localhost", "port": 5432}}}, f)

    with open(role_dir / "defaults" / "main" / "b.yml", "w") as f:
        yaml.dump({"myapp": {"db": {"name": "mydb"}, "cache": {"host": "redis"}}}, f)

    with open(role_dir / "tasks" / "main.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "test"}}], f)

    with open(tmp_path / "ansible.cfg", "w") as f:
        f.write("[defaults]\nhash_behaviour = merge\n")

    playbook_path = tmp_path / "playbook.yml"
    with open(playbook_path, "w") as f:
        yaml.dump([{"name": "Test", "hosts": "all", "roles": ["myapp"]}], f)

    plays = parse_playbook(str(playbook_path))
    play_vars = plays[0].vars

    assert play_vars["myapp"]["db"]["host"] == "localhost"
    assert play_vars["myapp"]["db"]["port"] == 5432
    assert play_vars["myapp"]["db"]["name"] == "mydb"
    assert play_vars["myapp"]["cache"]["host"] == "redis"


def test_role_defaults_main_directory_preferred_over_file(tmp_path):
    role_dir = tmp_path / "roles" / "myapp"
    (role_dir / "defaults" / "main").mkdir(parents=True)
    (role_dir / "tasks").mkdir(parents=True)

    with open(role_dir / "defaults" / "main" / "db.yml", "w") as f:
        yaml.dump({"host": "localhost"}, f)

    with open(role_dir / "defaults" / "main.yml", "w") as f:
        yaml.dump({"should_not": "appear"}, f)

    with open(role_dir / "tasks" / "main.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "test"}}], f)

    playbook_path = tmp_path / "playbook.yml"
    with open(playbook_path, "w") as f:
        yaml.dump([{"name": "Test", "hosts": "all", "roles": ["myapp"]}], f)

    plays = parse_playbook(str(playbook_path))
    play_vars = plays[0].vars

    assert play_vars["host"] == "localhost"
    assert "should_not" not in play_vars


def _make_parsed_play(play, play_idx, playbook_dir, playbook_filename):
    from unsible.resolver import PlayResolver
    from unsible.task_def import parse_handlers, parse_tasks

    task_defs = parse_tasks(play.tasks, playbook_filename)
    play_handlers = parse_handlers(play.handlers, playbook_filename) if play.handlers else []
    resolver = PlayResolver(playbook_dir, play_handlers, [])
    task_defs, lint_warnings = resolver.resolve(task_defs)
    return ParsedPlay(
        play_idx=play_idx,
        total_plays=1,
        play=play,
        parsed_tasks=task_defs,
        play_handlers=play_handlers,
        lint_warnings=lint_warnings,
        playbook_dir=playbook_dir,
        playbook_filename=playbook_filename,
    )


def test_group_specific_role_defaults(tmp_path):
    role_dir = tmp_path / "roles" / "myapp"
    (role_dir / "defaults").mkdir(parents=True)
    (role_dir / "tasks").mkdir(parents=True)

    with open(role_dir / "defaults" / "main.yml", "w") as f:
        yaml.dump({"port": 80, "env": "default"}, f)

    with open(role_dir / "defaults" / "web.yml", "w") as f:
        yaml.dump({"port": 443, "ssl": True}, f)

    # c.yml exists but host is not in group c, so it should NOT be loaded
    with open(role_dir / "defaults" / "db.yml", "w") as f:
        yaml.dump({"port": 5432, "db_only": True}, f)

    with open(role_dir / "tasks" / "main.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "test"}}], f)

    playbook_path = tmp_path / "playbook.yml"
    with open(playbook_path, "w") as f:
        yaml.dump([{"name": "Test", "hosts": "all", "roles": ["myapp"]}], f)

    plays = parse_playbook(str(playbook_path))
    assert len(plays) == 1

    inv = Inventory(
        hosts={"host1"},
        groups={"all": ["host1"], "web": ["host1"]},
    )

    parsed = _make_parsed_play(plays[0], 0, str(tmp_path), str(playbook_path))
    prepared = prepare_play(parsed, inv)
    assert prepared is not None

    host_vars = prepared.host_vars["host1"]
    assert host_vars["port"] == 443
    assert host_vars["ssl"] is True
    assert host_vars["env"] == "default"
    assert "db_only" not in host_vars


def test_group_defaults_overridden_by_play_vars(tmp_path):
    role_dir = tmp_path / "roles" / "myapp"
    (role_dir / "defaults").mkdir(parents=True)
    (role_dir / "tasks").mkdir(parents=True)

    with open(role_dir / "defaults" / "main.yml", "w") as f:
        yaml.dump({"port": 80, "env": "default"}, f)

    with open(role_dir / "defaults" / "web.yml", "w") as f:
        yaml.dump({"port": 443}, f)

    with open(role_dir / "tasks" / "main.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "test"}}], f)

    playbook_path = tmp_path / "playbook.yml"
    with open(playbook_path, "w") as f:
        yaml.dump(
            [{"name": "Test", "hosts": "all", "roles": ["myapp"], "vars": {"port": 9090}}],
            f,
        )

    plays = parse_playbook(str(playbook_path))
    inv = Inventory(
        hosts={"host1"},
        groups={"all": ["host1"], "web": ["host1"]},
    )

    parsed = _make_parsed_play(plays[0], 0, str(tmp_path), str(playbook_path))
    prepared = prepare_play(parsed, inv)
    assert prepared is not None

    # play vars (inline) should override both main defaults AND group defaults
    assert prepared.host_vars["host1"]["port"] == 9090


def test_group_defaults_different_hosts_get_different_defaults(tmp_path):
    role_dir = tmp_path / "roles" / "myapp"
    (role_dir / "defaults").mkdir(parents=True)
    (role_dir / "tasks").mkdir(parents=True)

    with open(role_dir / "defaults" / "main.yml", "w") as f:
        yaml.dump({"port": 80}, f)

    with open(role_dir / "defaults" / "web.yml", "w") as f:
        yaml.dump({"port": 443, "web_flag": True}, f)

    with open(role_dir / "defaults" / "db.yml", "w") as f:
        yaml.dump({"port": 5432, "db_flag": True}, f)

    with open(role_dir / "tasks" / "main.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "test"}}], f)

    playbook_path = tmp_path / "playbook.yml"
    with open(playbook_path, "w") as f:
        yaml.dump([{"name": "Test", "hosts": "all", "roles": ["myapp"]}], f)

    plays = parse_playbook(str(playbook_path))
    inv = Inventory(
        hosts={"web1", "db1"},
        groups={"all": ["web1", "db1"], "web": ["web1"], "db": ["db1"]},
    )

    parsed = _make_parsed_play(plays[0], 0, str(tmp_path), str(playbook_path))
    prepared = prepare_play(parsed, inv)
    assert prepared is not None

    web_vars = prepared.host_vars["web1"]
    assert web_vars["port"] == 443
    assert web_vars["web_flag"] is True
    assert "db_flag" not in web_vars

    db_vars = prepared.host_vars["db1"]
    assert db_vars["port"] == 5432
    assert db_vars["db_flag"] is True
    assert "web_flag" not in db_vars


def test_no_group_defaults_uses_main_only(tmp_path):
    role_dir = tmp_path / "roles" / "myapp"
    (role_dir / "defaults").mkdir(parents=True)
    (role_dir / "tasks").mkdir(parents=True)

    with open(role_dir / "defaults" / "main.yml", "w") as f:
        yaml.dump({"port": 80}, f)

    with open(role_dir / "tasks" / "main.yml", "w") as f:
        yaml.dump([{"debug": {"msg": "test"}}], f)

    playbook_path = tmp_path / "playbook.yml"
    with open(playbook_path, "w") as f:
        yaml.dump([{"name": "Test", "hosts": "all", "roles": ["myapp"]}], f)

    plays = parse_playbook(str(playbook_path))
    inv = Inventory(
        hosts={"host1"},
        groups={"all": ["host1"], "web": ["host1"]},
    )

    parsed = _make_parsed_play(plays[0], 0, str(tmp_path), str(playbook_path))
    prepared = prepare_play(parsed, inv)
    assert prepared is not None

    assert prepared.host_vars["host1"]["port"] == 80
