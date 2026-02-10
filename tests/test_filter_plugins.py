import tempfile
from pathlib import Path

from unsible.plan_context import PlanContext


def test_filter_plugin_loading():
    test_data_dir = Path(__file__).parent / "test_data"

    ctx = PlanContext(
        host="testhost",
        host_vars={},
        group_vars={},
        playbook_dir=str(test_data_dir),
        groups={},
        check_mode=False,
        warn=lambda *args: None,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        inventory_dir=".",
    )

    assert "custom_upper" in ctx.jinja_env.filters
    assert "custom_prefix" in ctx.jinja_env.filters
    assert "custom_join" in ctx.jinja_env.filters


def test_filter_plugin_usage():
    test_data_dir = Path(__file__).parent / "test_data"

    ctx = PlanContext(
        host="testhost",
        host_vars={},
        group_vars={},
        playbook_dir=str(test_data_dir),
        groups={},
        check_mode=False,
        warn=lambda *args: None,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        inventory_dir=".",
    )

    template = ctx.jinja_env.from_string("{{ 'hello' | custom_upper }}")
    result = template.render()
    assert result == "HELLO"

    template = ctx.jinja_env.from_string("{{ 'world' | custom_prefix('custom') }}")
    result = template.render()
    assert result == "custom:world"

    template = ctx.jinja_env.from_string("{{ [1, 2, 3] | custom_join('-') }}")
    result = template.render()
    assert result == "1-2-3"


def test_builtin_filters_still_work():
    test_data_dir = Path(__file__).parent / "test_data"

    ctx = PlanContext(
        host="testhost",
        host_vars={},
        group_vars={},
        playbook_dir=str(test_data_dir),
        groups={},
        check_mode=False,
        warn=lambda *args: None,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        inventory_dir=".",
    )

    template = ctx.jinja_env.from_string("{{ 'test' | upper }}")
    result = template.render()
    assert result == "TEST"

    template = ctx.jinja_env.from_string("{{ [1, 2, 3] | unique }}")
    result = template.render()
    assert result == "[1, 2, 3]"


def test_ansible_style_filter_plugin():
    test_data_dir = Path(__file__).parent / "test_data"

    ctx = PlanContext(
        host="testhost",
        host_vars={},
        group_vars={},
        playbook_dir=str(test_data_dir),
        groups={},
        check_mode=False,
        warn=lambda *args: None,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        inventory_dir=".",
    )

    assert "safe_divide" in ctx.jinja_env.filters
    assert "ensure_list" in ctx.jinja_env.filters

    # Test safe_divide
    template = ctx.jinja_env.from_string("{{ 10 | safe_divide(2) }}")
    result = template.render()
    assert result == "5.0"

    # Test ensure_list
    template = ctx.jinja_env.from_string("{{ 'test' | ensure_list }}")
    result = template.render()
    assert result == "['test']"

    template = ctx.jinja_env.from_string("{{ ['a', 'b'] | ensure_list }}")
    result = template.render()
    assert result == "['a', 'b']"


def test_filter_plugin_discovery_from_parent():
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create structure: tmpdir/plugins/filter/custom.py
        #                    tmpdir/playbooks/subdir/
        plugins_dir = Path(tmpdir) / "plugins" / "filter"
        plugins_dir.mkdir(parents=True)

        plugin_code = """
class FilterModule:
    def filters(self):
        return {"discovered": lambda x: f"found:{x}"}
"""
        (plugins_dir / "custom.py").write_text(plugin_code)

        # Create playbook directory deep in the tree
        playbook_dir = Path(tmpdir) / "playbooks" / "subdir"
        playbook_dir.mkdir(parents=True)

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

        assert "discovered" in ctx.jinja_env.filters

        template = ctx.jinja_env.from_string("{{ 'test' | discovered }}")
        result = template.render()
        assert result == "found:test"
