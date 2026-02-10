import tempfile
from pathlib import Path

from unsible.ansible_config import (
    find_ansible_cfg,
    parse_ansible_cfg,
    resolve_plugin_paths,
)
from unsible.plan_context import PlanContext


def test_find_ansible_cfg():
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        (root / "ansible.cfg").write_text("[defaults]\n")

        playbook_dir = root / "playbooks" / "subdir"
        playbook_dir.mkdir(parents=True)

        cfg_path = find_ansible_cfg(str(playbook_dir))
        assert cfg_path is not None
        assert cfg_path == root / "ansible.cfg"


def test_parse_ansible_cfg():
    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_path = Path(tmpdir) / "ansible.cfg"
        cfg_path.write_text("""[defaults]
filter_plugins = ./plugins/filter
lookup_plugins = ./custom/lookups
""")

        config = parse_ansible_cfg(cfg_path)
        assert config["filter_plugins"] == "./plugins/filter"
        assert config["lookup_plugins"] == "./custom/lookups"


def test_resolve_plugin_paths_with_ansible_cfg():
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)

        cfg_path = root / "ansible.cfg"
        cfg_path.write_text("[defaults]\nfilter_plugins = ./custom/filters\n")

        plugins_dir = root / "custom" / "filters"
        plugins_dir.mkdir(parents=True)

        playbook_dir = root / "playbooks"
        playbook_dir.mkdir()

        paths = resolve_plugin_paths(str(playbook_dir), "filter")

        assert plugins_dir in paths


def test_filter_loading_with_ansible_cfg():
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)

        cfg_path = root / "ansible.cfg"
        cfg_path.write_text("[defaults]\nfilter_plugins = ./custom/filters\n")

        plugins_dir = root / "custom" / "filters"
        plugins_dir.mkdir(parents=True)

        filter_code = """
class FilterModule:
    def filters(self):
        return {"cfg_filter": lambda x: f"cfg:{x}"}
"""
        (plugins_dir / "test.py").write_text(filter_code)

        playbook_dir = root / "playbooks"
        playbook_dir.mkdir()

        ctx = PlanContext(
            host="testhost",
            host_vars={},
            group_vars={},
            playbook_dir=str(playbook_dir),
            groups={},
            check_mode=False,
            warn=lambda *args: None,
            extra_vars={},
            safe_lookup_plugins=frozenset(),
            inventory_dir=".",
        )

        assert "cfg_filter" in ctx.jinja_env.filters

        template = ctx.jinja_env.from_string("{{ 'test' | cfg_filter }}")
        result = template.render()
        assert result == "cfg:test"


def test_multiple_plugin_paths():
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)

        cfg_path = root / "ansible.cfg"
        cfg_path.write_text("[defaults]\nfilter_plugins = ./cfg/filters\n")

        cfg_dir = root / "cfg" / "filters"
        cfg_dir.mkdir(parents=True)
        (cfg_dir / "test.py").write_text("""
class FilterModule:
    def filters(self):
        return {"priority": lambda x: "from_cfg"}
""")

        plugins_dir = root / "plugins" / "filter"
        plugins_dir.mkdir(parents=True)
        (plugins_dir / "test2.py").write_text("""
class FilterModule:
    def filters(self):
        return {"fallback": lambda x: "from_plugins"}
""")

        playbook_dir = root / "playbooks"
        playbook_dir.mkdir()

        ctx = PlanContext(
            host="testhost",
            host_vars={},
            group_vars={},
            playbook_dir=str(playbook_dir),
            groups={},
            check_mode=False,
            warn=lambda *args: None,
            extra_vars={},
            safe_lookup_plugins=frozenset(),
            inventory_dir=".",
        )

        assert "priority" in ctx.jinja_env.filters
        assert "fallback" in ctx.jinja_env.filters
