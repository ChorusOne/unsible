import pytest

from unsible.inventory import (
    HashBehaviour,
    Inventory,
    get_merged_host_vars,
    load_inventory_with_limit,
    match_host_pattern,
    parse_inventory,
    parse_yaml_inventory,
)


def test_simple_host_list():
    content = """
web1.example.com
web2.example.com
db1.example.com
"""

    result = parse_inventory(content)

    assert "web1.example.com" in result.hosts
    assert "web2.example.com" in result.hosts
    assert "db1.example.com" in result.hosts


def test_host_with_variables():
    content = """
web1.example.com ansible_host=192.168.1.10 ansible_port=22
web2.example.com ansible_host=192.168.1.11 http_port=8080
"""

    result = parse_inventory(content)

    assert result.host_vars["web1.example.com"]["ansible_host"] == "192.168.1.10"
    assert result.host_vars["web1.example.com"]["ansible_port"] == 22
    assert result.host_vars["web2.example.com"]["ansible_host"] == "192.168.1.11"
    assert result.host_vars["web2.example.com"]["http_port"] == 8080


def test_group_assignment():
    content = """
[webservers]
web1.example.com
web2.example.com

[databases]
db1.example.com
db2.example.com
"""

    result = parse_inventory(content)

    assert "webservers" in result.groups
    assert "web1.example.com" in result.groups["webservers"]
    assert "web2.example.com" in result.groups["webservers"]

    assert "databases" in result.groups
    assert "db1.example.com" in result.groups["databases"]
    assert "db2.example.com" in result.groups["databases"]


def test_group_with_host_variables():
    content = """
[webservers]
web1.example.com ansible_host=192.168.1.10
web2.example.com ansible_host=192.168.1.11
"""

    result = parse_inventory(content)

    assert "web1.example.com" in result.groups["webservers"]
    assert result.host_vars["web1.example.com"]["ansible_host"] == "192.168.1.10"
    assert result.host_vars["web2.example.com"]["ansible_host"] == "192.168.1.11"


def test_group_vars():
    content = """
[webservers]
web1.example.com
web2.example.com

[webservers:vars]
http_port=8080
ssl_enabled=true
"""

    result = parse_inventory(content)

    assert result.group_vars["webservers"]["http_port"] == 8080
    assert result.group_vars["webservers"]["ssl_enabled"]


def test_group_children():
    content = """
[webservers]
web1.example.com
web2.example.com

[databases]
db1.example.com

[production:children]
webservers
databases
"""

    result = parse_inventory(content)

    assert "production" in result.groups
    assert "web1.example.com" in result.groups["production"]
    assert "web2.example.com" in result.groups["production"]
    assert "db1.example.com" in result.groups["production"]


def test_comments_ignored():
    content = """
# This is a comment
web1.example.com  # inline comment

[webservers]  # group comment
web2.example.com
"""

    result = parse_inventory(content)

    assert "web1.example.com" in result.hosts
    assert "web2.example.com" in result.hosts


def test_mixed_hosts_and_groups():
    content = """
# Ungrouped hosts
control.example.com

[webservers]
web1.example.com ansible_host=192.168.1.10
web2.example.com ansible_host=192.168.1.11

[webservers:vars]
http_port=8080
ssl_cert=/etc/ssl/cert.pem

[databases]
db1.example.com
"""

    result = parse_inventory(content)

    assert "control.example.com" in result.hosts
    assert "web1.example.com" in result.groups["webservers"]
    assert "web2.example.com" in result.groups["webservers"]
    assert result.group_vars["webservers"]["http_port"] == 8080
    assert result.group_vars["webservers"]["ssl_cert"] == "/etc/ssl/cert.pem"
    assert result.host_vars["web1.example.com"]["ansible_host"] == "192.168.1.10"


def test_localhost_implicit():
    content = """
localhost ansible_connection=local
"""

    result = parse_inventory(content)

    assert "localhost" in result.hosts
    assert result.host_vars["localhost"]["ansible_connection"] == "local"


def test_empty_groups():
    content = """
[webservers]

[databases]
db1.example.com
"""

    result = parse_inventory(content)

    assert "webservers" in result.groups
    assert len(result.groups["webservers"]) == 0
    assert "db1.example.com" in result.groups["databases"]


def test_host_in_multiple_groups():
    content = """
[webservers]
server1.example.com

[databases]
server1.example.com
"""

    result = parse_inventory(content)

    assert "server1.example.com" in result.groups["webservers"]
    assert "server1.example.com" in result.groups["databases"]


def test_numeric_values_as_integers():
    content = """
web1.example.com port=8080 timeout=30
"""

    result = parse_inventory(content)

    assert result.host_vars["web1.example.com"]["port"] == 8080
    assert result.host_vars["web1.example.com"]["timeout"] == 30


def test_quoted_values():
    content = """
web1.example.com description="Web Server 1" path="/var/www/html"
"""

    result = parse_inventory(content)

    assert result.host_vars["web1.example.com"]["description"] == "Web Server 1"
    assert result.host_vars["web1.example.com"]["path"] == "/var/www/html"


def test_all_group_implicit():
    content = """
web1.example.com
web2.example.com

[databases]
db1.example.com
"""

    result = parse_inventory(content)

    assert "all" in result.groups
    assert "web1.example.com" in result.groups["all"]
    assert "web2.example.com" in result.groups["all"]
    assert "db1.example.com" in result.groups["all"]


def test_yaml_inventory_simple():
    data = {"all": {"hosts": {"web1": {"ansible_host": "192.168.1.10"}, "web2": {"ansible_host": "192.168.1.11"}}}}

    result = parse_yaml_inventory(data)

    assert "web1" in result.hosts
    assert "web2" in result.hosts
    assert result.host_vars["web1"]["ansible_host"] == "192.168.1.10"
    assert result.host_vars["web2"]["ansible_host"] == "192.168.1.11"


def test_yaml_inventory_with_groups():
    data = {
        "all": {
            "children": {
                "webservers": {
                    "hosts": {"web1": {"ansible_host": "192.168.1.10"}, "web2": {"ansible_host": "192.168.1.11"}},
                    "vars": {"http_port": 80},
                },
                "databases": {"hosts": {"db1": {"ansible_host": "192.168.1.20"}}, "vars": {"db_port": 5432}},
            },
            "vars": {"common_var": "shared value"},
        }
    }

    result = parse_yaml_inventory(data)

    assert sorted(result.hosts) == ["db1", "web1", "web2"]
    assert "webservers" in result.groups
    assert "databases" in result.groups
    assert "web1" in result.groups["webservers"]
    assert "web2" in result.groups["webservers"]
    assert "db1" in result.groups["databases"]
    assert result.group_vars["all"]["common_var"] == "shared value"
    assert result.group_vars["webservers"]["http_port"] == 80
    assert result.group_vars["databases"]["db_port"] == 5432


def test_yaml_inventory_nested_children():
    data = {
        "all": {
            "children": {
                "webservers": {"hosts": {"web1": None, "web2": None}},
                "production": {"children": {"webservers": None}},
            }
        }
    }

    result = parse_yaml_inventory(data)

    assert "web1" in result.hosts
    assert "web2" in result.hosts
    assert "web1" in result.groups["production"]
    assert "web2" in result.groups["production"]


def test_yaml_file_parsing(tmp_path):
    inv_file = tmp_path / "inventory.yaml"
    inv_file.write_text("""
all:
  children:
    webservers:
      hosts:
        web1:
          ansible_host: 192.168.1.10
        web2:
          ansible_host: 192.168.1.11
      vars:
        http_port: 80
  vars:
    common_var: "shared"
""")

    result = load_inventory_with_limit(str(inv_file))

    assert "web1" in result.hosts
    assert "web2" in result.hosts
    assert result.host_vars["web1"]["ansible_host"] == "192.168.1.10"
    assert result.group_vars["all"]["common_var"] == "shared"
    assert result.group_vars["webservers"]["http_port"] == 80


def test_json_file_parsing(tmp_path):
    inv_file = tmp_path / "inventory.json"
    inv_file.write_text("""
{
  "all": {
    "hosts": {
      "web1": {"ansible_host": "192.168.1.10"},
      "web2": {"ansible_host": "192.168.1.11"}
    },
    "vars": {
      "common_var": "shared"
    }
  }
}
""")

    result = load_inventory_with_limit(str(inv_file))

    assert "web1" in result.hosts
    assert "web2" in result.hosts
    assert result.host_vars["web1"]["ansible_host"] == "192.168.1.10"
    assert result.group_vars["all"]["common_var"] == "shared"


def test_directory_inventory_mixed_formats(tmp_path):
    (tmp_path / "01-hosts.ini").write_text("""
[webservers]
web1
web2
""")

    (tmp_path / "02-databases.yaml").write_text("""
all:
  children:
    databases:
      hosts:
        db1:
          ansible_host: 10.0.0.1
""")

    result = load_inventory_with_limit(str(tmp_path))

    assert sorted(result.hosts) == ["db1", "web1", "web2"]
    assert "webservers" in result.groups
    assert "databases" in result.groups
    assert "web1" in result.groups["webservers"]
    assert "web2" in result.groups["webservers"]
    assert "db1" in result.groups["databases"]
    assert result.host_vars["db1"]["ansible_host"] == "10.0.0.1"


def test_directory_inventory_with_group_vars(tmp_path):
    (tmp_path / "hosts.ini").write_text("""
[webservers]
web1
web2

[databases]
db1
""")

    group_vars_dir = tmp_path / "group_vars"
    group_vars_dir.mkdir()

    (group_vars_dir / "all.yml").write_text("""
common_package: nginx
""")

    (group_vars_dir / "webservers.yml").write_text("""
web_port: 8080
ssl_enabled: true
""")

    result = load_inventory_with_limit(str(tmp_path))

    assert result.group_vars["all"]["common_package"] == "nginx"
    assert result.group_vars["webservers"]["web_port"] == 8080
    assert result.group_vars["webservers"]["ssl_enabled"] is True


def test_directory_inventory_with_host_vars(tmp_path):
    (tmp_path / "hosts.ini").write_text("""
[webservers]
web1
web2
""")

    host_vars_dir = tmp_path / "host_vars"
    host_vars_dir.mkdir()

    (host_vars_dir / "web1.yml").write_text("""
special_config: true
custom_port: 9000
""")

    (host_vars_dir / "web2.yaml").write_text("""
special_config: false
""")

    result = load_inventory_with_limit(str(tmp_path))

    assert result.host_vars["web1"]["special_config"] is True
    assert result.host_vars["web1"]["custom_port"] == 9000
    assert result.host_vars["web2"]["special_config"] is False


def test_directory_inventory_host_vars_directory(tmp_path):
    (tmp_path / "hosts.ini").write_text("""
[webservers]
web1
""")

    host_vars_dir = tmp_path / "host_vars" / "web1"
    host_vars_dir.mkdir(parents=True)

    (host_vars_dir / "01-basic.yml").write_text("""
var1: value1
""")

    (host_vars_dir / "02-advanced.yml").write_text("""
var2: value2
""")

    result = load_inventory_with_limit(str(tmp_path))

    assert result.host_vars["web1"]["var1"] == "value1"
    assert result.host_vars["web1"]["var2"] == "value2"


def test_directory_inventory_group_vars_directory(tmp_path):
    (tmp_path / "hosts.ini").write_text("""
[webservers]
web1
""")

    group_vars_dir = tmp_path / "group_vars" / "webservers"
    group_vars_dir.mkdir(parents=True)

    (group_vars_dir / "01-ports.yml").write_text("""
http_port: 80
https_port: 443
""")

    (group_vars_dir / "02-paths.yml").write_text("""
web_root: /var/www
""")

    result = load_inventory_with_limit(str(tmp_path))

    assert result.group_vars["webservers"]["http_port"] == 80
    assert result.group_vars["webservers"]["https_port"] == 443
    assert result.group_vars["webservers"]["web_root"] == "/var/www"


def test_single_yaml_file_with_vars_dirs(tmp_path):
    inv_file = tmp_path / "inventory.yaml"
    inv_file.write_text("""
all:
  children:
    webservers:
      hosts:
        web1: {}
""")

    group_vars_dir = tmp_path / "group_vars"
    group_vars_dir.mkdir()
    (group_vars_dir / "all.yml").write_text("common_var: shared")

    host_vars_dir = tmp_path / "host_vars"
    host_vars_dir.mkdir()
    (host_vars_dir / "web1.yml").write_text("host_specific: value")

    result = load_inventory_with_limit(str(inv_file))

    assert result.group_vars["all"]["common_var"] == "shared"
    assert result.host_vars["web1"]["host_specific"] == "value"


def test_directory_inventory_children_across_files(tmp_path):
    (tmp_path / "01-groups.ini").write_text("""
[group1]

[parent_group:children]
group1
""")

    (tmp_path / "02-hosts.yaml").write_text("""
group1:
  hosts:
    host1: {}
    host2: {}
""")

    result = load_inventory_with_limit(str(tmp_path))

    assert "parent_group" in result.groups
    assert "group1" in result.groups
    assert "host1" in result.groups["group1"]
    assert "host2" in result.groups["group1"]
    assert "host1" in result.groups["parent_group"]
    assert "host2" in result.groups["parent_group"]


def test_inventory_files_sorted_alphabetically(tmp_path):
    (tmp_path / "03-last.ini").write_text("[group3]\nhost3")
    (tmp_path / "01-first.ini").write_text("[group1]\nhost1")
    (tmp_path / "02-second.ini").write_text("[group2]\nhost2")

    result = load_inventory_with_limit(str(tmp_path))

    assert "host1" in result.hosts
    assert "host2" in result.hosts
    assert "host3" in result.hosts
    assert "group1" in result.groups
    assert "group2" in result.groups
    assert "group3" in result.groups


def test_inventory_files_without_extension(tmp_path):
    (tmp_path / "01-hosts").write_text("[webservers]\nweb1\nweb2\n")
    (tmp_path / "02-owners").write_text("[owner_team1]\nweb1\n")

    group_vars_dir = tmp_path / "group_vars"
    group_vars_dir.mkdir()
    (group_vars_dir / "owner_team1.yml").write_text("owner_team: team1\n")

    result = load_inventory_with_limit(str(tmp_path))

    assert "web1" in result.hosts
    assert "web2" in result.hosts
    assert "webservers" in result.groups
    assert "owner_team1" in result.groups
    assert "web1" in result.groups["owner_team1"]
    assert result.group_vars["owner_team1"]["owner_team"] == "team1"


@pytest.mark.parametrize(
    "pattern,expected_hosts",
    [
        ("all", {"web1", "web2", "db1", "localhost"}),
        ("all,!localhost", {"web1", "web2", "db1"}),
        ("webservers,!web1", {"web2"}),
        ("webservers", {"web1", "web2"}),
        ("databases", {"db1"}),
        ("localhost", {"localhost"}),
        ("all,!webservers", {"db1", "localhost"}),
        ("all,!webservers,!localhost", {"db1"}),
    ],
)
def test_match_host_pattern_with_negation(pattern, expected_hosts):
    hosts = {"localhost", "web1", "web2", "db1"}
    groups = {"all": ["localhost", "web1", "web2", "db1"], "webservers": ["web1", "web2"], "databases": ["db1"]}
    inv = Inventory(hosts=hosts, groups=groups)

    result = match_host_pattern(pattern, inv)

    assert result == expected_hosts


@pytest.fixture
def inv_dir_with_groups(tmp_path):
    (tmp_path / "hosts.ini").write_text("""
[webservers]
web1
web2

[databases]
db1

[misc]
bastion
localhost
""")
    return tmp_path


@pytest.mark.parametrize(
    "limit,expected_hosts",
    [
        ("all,!bastion,!localhost", {"web1", "web2", "db1"}),
        ("all,!misc", {"web1", "web2", "db1"}),
        ("all", {"web1", "web2", "db1", "bastion", "localhost"}),
        ("webservers", {"web1", "web2"}),
        ("webservers,!web1", {"web2"}),
        ("web1", {"web1"}),
        ("all,!webservers,!databases", {"bastion", "localhost"}),
    ],
)
def test_limit_with_negation(inv_dir_with_groups, limit, expected_hosts):
    result = load_inventory_with_limit(str(inv_dir_with_groups), limit=limit)
    assert result.hosts == expected_hosts


def test_match_host_pattern_with_list():
    hosts = {"localhost", "web1", "web2", "db1"}
    groups = {"all": ["localhost", "web1", "web2", "db1"], "webservers": ["web1", "web2"], "databases": ["db1"]}
    inv = Inventory(hosts=hosts, groups=groups)

    result = match_host_pattern(["web1", "db1"], inv)
    assert result == {"web1", "db1"}

    result = match_host_pattern(["webservers", "databases"], inv)
    assert result == {"web1", "web2", "db1"}


def test_hash_behaviour_replace_overwrites_dicts(tmp_path):
    (tmp_path / "hosts.ini").write_text("[webservers]\nweb1\n")

    group_vars_dir = tmp_path / "group_vars"
    group_vars_dir.mkdir()
    (group_vars_dir / "all.yml").write_text("config:\n  a: 1\n  b: 2\n")
    (group_vars_dir / "webservers.yml").write_text("config:\n  c: 3\n")

    inv = load_inventory_with_limit(str(tmp_path), hash_behaviour=HashBehaviour.REPLACE)
    merged = get_merged_host_vars(inv, "web1")

    assert merged["config"] == {"c": 3}


def test_hash_behaviour_merge_deep_merges_dicts(tmp_path):
    (tmp_path / "hosts.ini").write_text("[webservers]\nweb1\n")

    group_vars_dir = tmp_path / "group_vars"
    group_vars_dir.mkdir()
    (group_vars_dir / "all.yml").write_text("config:\n  a: 1\n  b: 2\n")
    (group_vars_dir / "webservers.yml").write_text("config:\n  c: 3\n")

    inv = load_inventory_with_limit(str(tmp_path), hash_behaviour=HashBehaviour.MERGE)
    merged = get_merged_host_vars(inv, "web1")

    assert merged["config"] == {"a": 1, "b": 2, "c": 3}


def test_hash_behaviour_merge_nested_dicts(tmp_path):
    (tmp_path / "hosts.ini").write_text("[webservers]\nweb1\n")

    group_vars_dir = tmp_path / "group_vars"
    group_vars_dir.mkdir()
    (group_vars_dir / "all.yml").write_text("config:\n  db:\n    host: localhost\n    port: 5432\n")
    (group_vars_dir / "webservers.yml").write_text("config:\n  db:\n    name: mydb\n")

    inv = load_inventory_with_limit(str(tmp_path), hash_behaviour=HashBehaviour.MERGE)
    merged = get_merged_host_vars(inv, "web1")

    assert merged["config"] == {"db": {"host": "localhost", "port": 5432, "name": "mydb"}}


def test_hash_behaviour_merge_host_vars_override(tmp_path):
    (tmp_path / "hosts.ini").write_text("[webservers]\nweb1\n")

    group_vars_dir = tmp_path / "group_vars"
    group_vars_dir.mkdir()
    (group_vars_dir / "all.yml").write_text("config:\n  a: 1\n  b: 2\n")

    host_vars_dir = tmp_path / "host_vars"
    host_vars_dir.mkdir()
    (host_vars_dir / "web1.yml").write_text("config:\n  b: 99\n  c: 3\n")

    inv = load_inventory_with_limit(str(tmp_path), hash_behaviour=HashBehaviour.MERGE)
    merged = get_merged_host_vars(inv, "web1")

    assert merged["config"] == {"a": 1, "b": 99, "c": 3}


def test_hash_behaviour_merge_multiple_files_in_group_dir(tmp_path):
    (tmp_path / "hosts.ini").write_text("[webservers]\nweb1\n")

    group_vars_dir = tmp_path / "group_vars" / "webservers"
    group_vars_dir.mkdir(parents=True)
    (group_vars_dir / "01-base.yml").write_text("config:\n  a: 1\n  b: 2\n")
    (group_vars_dir / "02-override.yml").write_text("config:\n  b: 99\n  c: 3\n")

    inv = load_inventory_with_limit(str(tmp_path), hash_behaviour=HashBehaviour.MERGE)
    merged = get_merged_host_vars(inv, "web1")

    assert merged["config"] == {"a": 1, "b": 99, "c": 3}


def test_role_defaults_do_not_override_group_vars(tmp_path):
    (tmp_path / "hosts.ini").write_text("[skale]\nnode1\n")

    group_vars_dir = tmp_path / "group_vars"
    group_vars_dir.mkdir()
    (group_vars_dir / "skale.yml").write_text("docker_ce_version: '5:28.5.2'\n")

    inv = load_inventory_with_limit(str(tmp_path))
    role_defaults = {"docker_ce_version": ""}
    merged = get_merged_host_vars(inv, "node1", role_defaults=role_defaults, playbook_dir=str(tmp_path))

    assert merged["docker_ce_version"] == "5:28.5.2"


def test_play_vars_override_group_vars(tmp_path):
    (tmp_path / "hosts.ini").write_text("[skale]\nnode1\n")

    group_vars_dir = tmp_path / "group_vars"
    group_vars_dir.mkdir()
    (group_vars_dir / "skale.yml").write_text("my_var: from_group\n")

    inv = load_inventory_with_limit(str(tmp_path))
    play_vars = {"my_var": "from_play"}
    merged = get_merged_host_vars(inv, "node1", play_vars=play_vars, playbook_dir=str(tmp_path))

    assert merged["my_var"] == "from_play"
