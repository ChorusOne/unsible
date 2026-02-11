import yaml

from unsible.play import parse_playbook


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
