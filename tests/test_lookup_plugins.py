import tempfile
from pathlib import Path

from tests.helpers import make_context


def test_lookup_plugin_basic():
    with tempfile.TemporaryDirectory() as tmpdir:
        playbook_dir = Path(tmpdir)
        lookup_plugins_dir = playbook_dir / "lookup_plugins"
        lookup_plugins_dir.mkdir()

        plugin_code = """
class LookupModule:
    def run(self, terms, variables=None, **kwargs):
        return [f"result: {term}" for term in terms]
"""
        (lookup_plugins_dir / "test_plugin.py").write_text(plugin_code)

        ctx = make_context(
            host="testhost",
            host_vars={},
            group_vars={},
            playbook_dir=str(playbook_dir),
            groups={},
            check_mode=False,
            warn=lambda *args: None,
            extra_vars={},
            safe_lookup_plugins=frozenset({"test_plugin"}),
            inventory_dir=".",
        )

        ctx.current_task_def = {}
        result = ctx._do_lookup("test_plugin", "foo", "bar")
        assert result == ["result: foo", "result: bar"]


def test_lookup_plugin_single_result():
    with tempfile.TemporaryDirectory() as tmpdir:
        playbook_dir = Path(tmpdir)
        lookup_plugins_dir = playbook_dir / "lookup_plugins"
        lookup_plugins_dir.mkdir()

        plugin_code = """
class LookupModule:
    def run(self, terms, variables=None, **kwargs):
        return ["single_value"]
"""
        (lookup_plugins_dir / "single.py").write_text(plugin_code)

        ctx = make_context(
            host="testhost",
            host_vars={},
            group_vars={},
            playbook_dir=str(playbook_dir),
            groups={},
            check_mode=False,
            warn=lambda *args: None,
            extra_vars={},
            safe_lookup_plugins=frozenset({"single"}),
            inventory_dir=".",
        )

        ctx.current_task_def = {}
        result = ctx._do_lookup("single")
        assert result == "single_value"


def test_lookup_plugin_role_override():
    with tempfile.TemporaryDirectory() as tmpdir:
        playbook_dir = Path(tmpdir)

        playbook_plugins = playbook_dir / "lookup_plugins"
        playbook_plugins.mkdir()
        (playbook_plugins / "override.py").write_text("""
class LookupModule:
    def run(self, terms, variables=None, **kwargs):
        return ["playbook"]
""")

        roles_dir = playbook_dir / "roles"
        roles_dir.mkdir()
        role_dir = roles_dir / "test_role"
        role_dir.mkdir()
        role_plugins = role_dir / "lookup_plugins"
        role_plugins.mkdir()
        (role_plugins / "override.py").write_text("""
class LookupModule:
    def run(self, terms, variables=None, **kwargs):
        return ["role"]
""")

        ctx = make_context(
            host="testhost",
            host_vars={},
            group_vars={},
            playbook_dir=str(playbook_dir),
            groups={},
            check_mode=False,
            warn=lambda *args: None,
            extra_vars={},
            safe_lookup_plugins=frozenset({"override"}),
            inventory_dir=".",
        )

        ctx.current_task_def = {}
        result_no_role = ctx._do_lookup("override")
        assert result_no_role == "playbook"

        with ctx.scoped(role="test_role"):
            ctx.current_task_def = {}
            result_with_role = ctx._do_lookup("override")
            assert result_with_role == "role"

        ctx.current_task_def = {}
        result_after_scope = ctx._do_lookup("override")
        assert result_after_scope == "playbook"


def test_lookup_plugin_caching():
    with tempfile.TemporaryDirectory() as tmpdir:
        playbook_dir = Path(tmpdir)
        lookup_plugins_dir = playbook_dir / "lookup_plugins"
        lookup_plugins_dir.mkdir()

        plugin_code = """
class LookupModule:
    def __init__(self):
        self.call_count = 0

    def run(self, terms, variables=None, **kwargs):
        self.call_count += 1
        return [f"call_{self.call_count}"]
"""
        (lookup_plugins_dir / "cached.py").write_text(plugin_code)

        ctx = make_context(
            host="testhost",
            host_vars={},
            group_vars={},
            playbook_dir=str(playbook_dir),
            groups={},
            check_mode=False,
            warn=lambda *args: None,
            extra_vars={},
            safe_lookup_plugins=frozenset({"cached"}),
            inventory_dir=".",
        )

        ctx.current_task_def = {}
        result1 = ctx._do_lookup("cached")
        result2 = ctx._do_lookup("cached")

        assert result1 == "call_1"
        assert result2 == "call_2"


def test_lookup_plugin_with_variables():
    with tempfile.TemporaryDirectory() as tmpdir:
        playbook_dir = Path(tmpdir)
        lookup_plugins_dir = playbook_dir / "lookup_plugins"
        lookup_plugins_dir.mkdir()

        plugin_code = """
class LookupModule:
    def run(self, terms, variables=None, **kwargs):
        var_value = variables.get("test_var", "not_found")
        return [f"{term}_{var_value}" for term in terms]
"""
        (lookup_plugins_dir / "with_vars.py").write_text(plugin_code)

        ctx = make_context(
            host="testhost",
            host_vars={},
            group_vars={},
            playbook_dir=str(playbook_dir),
            groups={},
            check_mode=False,
            warn=lambda *args: None,
            extra_vars={},
            safe_lookup_plugins=frozenset({"with_vars"}),
            inventory_dir=".",
        )

        ctx.register_static_var("test_var", "hello")
        ctx.current_task_def = {}
        result = ctx._do_lookup("with_vars", "foo")

        assert result == "foo_hello"


def test_lookup_plugin_blocked_by_whitelist():
    with tempfile.TemporaryDirectory() as tmpdir:
        playbook_dir = Path(tmpdir)
        lookup_plugins_dir = playbook_dir / "lookup_plugins"
        lookup_plugins_dir.mkdir()

        plugin_code = """
class LookupModule:
    def run(self, terms, variables=None, **kwargs):
        return ["should_not_load"]
"""
        (lookup_plugins_dir / "blocked_plugin.py").write_text(plugin_code)

        warnings = []

        ctx = make_context(
            host="testhost",
            host_vars={},
            group_vars={},
            playbook_dir=str(playbook_dir),
            groups={},
            check_mode=False,
            warn=lambda msg, cat, td: warnings.append(msg),
            extra_vars={},
            safe_lookup_plugins=frozenset(),
            inventory_dir=".",
        )

        ctx.current_task_def = {}
        result = ctx._do_lookup("blocked_plugin")
        assert result is None
        assert any("not implemented" in w for w in warnings)


def test_lookup_plugin_whitelist_selective():
    with tempfile.TemporaryDirectory() as tmpdir:
        playbook_dir = Path(tmpdir)
        lookup_plugins_dir = playbook_dir / "lookup_plugins"
        lookup_plugins_dir.mkdir()

        (lookup_plugins_dir / "allowed.py").write_text("""
class LookupModule:
    def run(self, terms, variables=None, **kwargs):
        return ["allowed_result"]
""")
        (lookup_plugins_dir / "denied.py").write_text("""
class LookupModule:
    def run(self, terms, variables=None, **kwargs):
        return ["denied_result"]
""")

        ctx = make_context(
            host="testhost",
            host_vars={},
            group_vars={},
            playbook_dir=str(playbook_dir),
            groups={},
            check_mode=False,
            warn=lambda *args: None,
            extra_vars={},
            safe_lookup_plugins=frozenset({"allowed"}),
            inventory_dir=".",
        )

        ctx.current_task_def = {}
        assert ctx._do_lookup("allowed") == "allowed_result"
        assert ctx._do_lookup("denied") is None
