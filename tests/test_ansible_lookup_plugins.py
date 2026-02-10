from pathlib import Path

from unsible.plan_context import PlanContext


def test_ansible_compatible_lookup_plugin_loading():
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
        safe_lookup_plugins=frozenset({"global_lookup"}),
        inventory_dir=".",
    )

    ctx.current_task_def = {}

    result = ctx._do_lookup("global_lookup", "foo", "bar")
    assert result == ["global:foo", "global:bar"]


def test_ansible_role_specific_lookup_plugin():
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
        safe_lookup_plugins=frozenset({"example_lookup"}),
        inventory_dir=".",
    )

    plugin_file = ctx._find_lookup_plugin_file("example_lookup")
    assert plugin_file is None

    with ctx.scoped(role="test_role"):
        plugin_file = ctx._find_lookup_plugin_file("example_lookup")
        assert plugin_file is not None
        assert "test_role" in str(plugin_file)


def test_ansible_lookup_plugin_with_variables():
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
        safe_lookup_plugins=frozenset({"example_lookup"}),
        inventory_dir=".",
    )

    ctx.register_static_var("lookup_prefix", "custom")
    ctx.register_static_var("lookup_suffix", "end")

    with ctx.scoped(role="test_role"):
        ctx.current_task_def = {}
        result = ctx._do_lookup("example_lookup", "test")

        assert isinstance(result, dict)
        assert result["term"] == "test"
        assert result["prefix"] == "custom"
        assert result["suffix"] == "end"
        assert result["transformed"] == "custom_test_end"


def test_ansible_lookup_plugin_multiple_terms():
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
        safe_lookup_plugins=frozenset({"example_lookup"}),
        inventory_dir=".",
    )

    with ctx.scoped(role="test_role"):
        ctx.current_task_def = {}
        result = ctx._do_lookup("example_lookup", "one", "two", "three")

        assert isinstance(result, list)
        assert len(result) == 3
        assert result[0]["term"] == "one"
        assert result[1]["term"] == "two"
        assert result[2]["term"] == "three"


def test_ansible_lookup_plugin_caching_by_role():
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
        safe_lookup_plugins=frozenset({"example_lookup", "global_lookup"}),
        inventory_dir=".",
    )

    with ctx.scoped(role="test_role"):
        ctx.current_task_def = {}
        result1 = ctx._do_lookup("example_lookup", "test")

        cache_key = ("example_lookup", "test_role")
        assert cache_key in ctx._lookup_plugin_cache

    ctx.current_task_def = {}
    result2 = ctx._do_lookup("global_lookup", "test")

    global_cache_key = ("global_lookup", None)
    assert global_cache_key in ctx._lookup_plugin_cache
