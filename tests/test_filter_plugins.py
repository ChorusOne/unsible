import tempfile
from pathlib import Path

from tests.helpers import make_context


def test_filter_plugin_loading():
    test_data_dir = Path(__file__).parent / "test_data"

    ctx = make_context(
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

    assert ctx.jinja_env.render_str("{{ 'hello' | custom_upper }}") == "HELLO"
    assert ctx.jinja_env.render_str("{{ 'world' | custom_prefix('test') }}") == "test:world"
    assert ctx.jinja_env.render_str("{{ [1, 2, 3] | custom_join('-') }}") == "1-2-3"


def test_filter_plugin_usage():
    test_data_dir = Path(__file__).parent / "test_data"

    ctx = make_context(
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

    assert ctx.jinja_env.render_str("{{ 'hello' | custom_upper }}") == "HELLO"
    assert ctx.jinja_env.render_str("{{ 'world' | custom_prefix('custom') }}") == "custom:world"
    assert ctx.jinja_env.render_str("{{ [1, 2, 3] | custom_join('-') }}") == "1-2-3"


def test_builtin_filters_still_work():
    test_data_dir = Path(__file__).parent / "test_data"

    ctx = make_context(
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

    assert ctx.jinja_env.render_str("{{ 'test' | upper }}") == "TEST"
    assert ctx.jinja_env.render_str("{{ [1, 2, 3] | unique }}") == "[1, 2, 3]"


def test_ansible_style_filter_plugin():
    test_data_dir = Path(__file__).parent / "test_data"

    ctx = make_context(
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

    assert ctx.jinja_env.render_str("{{ 10 | safe_divide(2) }}") == "5.0"
    assert ctx.jinja_env.render_str("{{ 'test' | ensure_list }}") == "['test']"
    assert ctx.jinja_env.render_str("{{ ['a', 'b'] | ensure_list }}") == "['a', 'b']"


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

        ctx = make_context(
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

        assert ctx.jinja_env.render_str("{{ 'test' | discovered }}") == "found:test"
