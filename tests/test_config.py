import os
import textwrap

import pytest

from tests.helpers import _mark_recursive
from unsible.config import DEFAULT_CONFIG, list_lints, load_config
from unsible.errors import Diagnostic, TaskLocation
from unsible.lints import ALL_LINTS, LINT_REGISTRY, get_active_lints
from unsible.resolver import PlayResolver
from unsible.rule import Rule, Severity
from unsible.task_def import parse_tasks


def _write_toml(tmp_path, content):
    p = tmp_path / "unsible_config.toml"
    p.write_text(textwrap.dedent(content))
    return str(p)


def _make_diagnostic(source_file="playbook.yml", rule_id="no-jinja-when"):
    rule = Rule(id=rule_id, severity=Severity.WARNING, description="test")
    loc = TaskLocation(source_file=source_file, task_module="debug")
    return Diagnostic(message="test", rule=rule, location=loc)


def test_default_config():
    assert DEFAULT_CONFIG.safe_lookup_plugins == frozenset()
    assert DEFAULT_CONFIG.disabled_lints == frozenset()
    assert DEFAULT_CONFIG.overrides == {}
    assert DEFAULT_CONFIG.warning_filter is None


def test_minimal_config(tmp_path):
    path = _write_toml(tmp_path, "")
    config = load_config(path)
    assert config.safe_lookup_plugins == frozenset()
    assert config.disabled_lints == frozenset()
    assert config.overrides == {}


def test_safe_lookup_plugins(tmp_path):
    path = _write_toml(tmp_path, 'safe_lookup_plugins = ["my_lookup", "other"]')
    config = load_config(path)
    assert config.safe_lookup_plugins == frozenset(["my_lookup", "other"])


def test_disabled_lints(tmp_path):
    path = _write_toml(tmp_path, 'disabled_lints = ["no-jinja-when", "risky-octal"]')
    config = load_config(path)
    assert config.disabled_lints == frozenset(["no-jinja-when", "risky-octal"])


def test_disabled_lints_unknown_id_fails(tmp_path):
    path = _write_toml(tmp_path, 'disabled_lints = ["no-jinja-when", "nonexistent-lint"]')
    with pytest.raises(ValueError, match="Unknown rule IDs in disabled_lints"):
        load_config(path)


def test_disabled_lints_accepts_builtin_rules(tmp_path):
    path = _write_toml(tmp_path, 'disabled_lints = ["handler-conflict", "unknown-handler"]')
    config = load_config(path)
    assert config.disabled_lints == frozenset(["handler-conflict", "unknown-handler"])


def test_overrides_ignore_files(tmp_path):
    path = _write_toml(
        tmp_path,
        """\
        [overrides.no-jinja-when]
        ignore_files = ["legacy/*.yml", "roles/old/*"]
    """,
    )
    config = load_config(path)
    assert "no-jinja-when" in config.overrides
    assert config.overrides["no-jinja-when"].ignore_files == [
        os.path.normpath(os.path.join(str(tmp_path), "legacy/*.yml")),
        os.path.normpath(os.path.join(str(tmp_path), "roles/old/*")),
    ]


def test_overrides_unknown_lint_id_fails(tmp_path):
    path = _write_toml(
        tmp_path,
        """\
        [overrides.nonexistent-lint]
        ignore_files = ["foo.yml"]
    """,
    )
    with pytest.raises(ValueError, match="Unknown lint IDs in overrides"):
        load_config(path)


def test_warning_filter_loading(tmp_path):
    filter_py = tmp_path / "my_filter.py"
    filter_py.write_text(
        textwrap.dedent("""\
        class _Filter:
            def should_show(self, diagnostic):
                return "legacy" not in diagnostic.location.source_file
            def should_promote_to_error(self, diagnostic):
                return False

        def create_filter():
            return _Filter()
    """)
    )
    path = _write_toml(tmp_path, f'warning_filter = "{filter_py}"')
    config = load_config(path)
    assert config.warning_filter is not None

    diag_show = _make_diagnostic(source_file="playbook.yml")
    assert config.warning_filter.should_show(diag_show) is True

    diag_hide = _make_diagnostic(source_file="legacy/old.yml")
    assert config.warning_filter.should_show(diag_hide) is False


def test_warning_filter_missing_file(tmp_path):
    path = _write_toml(tmp_path, 'warning_filter = "/nonexistent/filter.py"')
    with pytest.raises(ValueError, match="Could not load warning filter"):
        load_config(path)


def test_warning_filter_missing_create_filter(tmp_path):
    filter_py = tmp_path / "bad_filter.py"
    filter_py.write_text("x = 1\n")
    path = _write_toml(tmp_path, f'warning_filter = "{filter_py}"')
    with pytest.raises(ValueError, match="must define create_filter"):
        load_config(path)


def test_warning_filter_missing_should_show_method(tmp_path):
    filter_py = tmp_path / "bad_filter.py"
    filter_py.write_text(
        textwrap.dedent("""\
        class _Filter:
            pass

        def create_filter():
            return _Filter()
    """)
    )
    path = _write_toml(tmp_path, f'warning_filter = "{filter_py}"')
    with pytest.raises(ValueError, match="should_show"):
        load_config(path)


def test_get_active_lints_empty_disabled_returns_all():
    result = get_active_lints(frozenset())
    assert result == ALL_LINTS


def test_get_active_lints_excludes_disabled():
    result = get_active_lints(frozenset(["no-jinja-when"]))
    assert len(result) == len(ALL_LINTS) - 1
    assert all(fn is not LINT_REGISTRY["no-jinja-when"] for fn in result)


def test_should_show_no_overrides():
    diag = _make_diagnostic()
    assert DEFAULT_CONFIG.should_show(diag) is True


def test_should_show_disabled_lint(tmp_path):
    path = _write_toml(tmp_path, 'disabled_lints = ["no-jinja-when"]')
    config = load_config(path)
    diag = _make_diagnostic(rule_id="no-jinja-when")
    assert config.should_show(diag) is False

    diag_other = _make_diagnostic(rule_id="risky-octal")
    assert config.should_show(diag_other) is True


def test_should_show_override_exact_match(tmp_path):
    path = _write_toml(
        tmp_path,
        """\
        [overrides.no-jinja-when]
        ignore_files = ["playbook.yml"]
    """,
    )
    config = load_config(path)
    diag = _make_diagnostic(source_file=str(tmp_path / "playbook.yml"))
    assert config.should_show(diag) is False


def test_should_show_override_glob_match(tmp_path):
    path = _write_toml(
        tmp_path,
        """\
        [overrides.no-jinja-when]
        ignore_files = ["roles/myrole/*"]
    """,
    )
    config = load_config(path)
    diag_match = _make_diagnostic(source_file=str(tmp_path / "roles/myrole/tasks/main.yml"))
    assert config.should_show(diag_match) is False

    diag_nomatch = _make_diagnostic(source_file=str(tmp_path / "roles/otherrole/tasks/main.yml"))
    assert config.should_show(diag_nomatch) is True


def test_should_show_override_recursive_glob(tmp_path):
    path = _write_toml(
        tmp_path,
        """\
        [overrides.no-jinja-when]
        ignore_files = ["legacy/**"]
    """,
    )
    config = load_config(path)
    diag = _make_diagnostic(source_file=str(tmp_path / "legacy/deep/nested/file.yml"))
    assert config.should_show(diag) is False


def test_should_show_override_does_not_match_other_rule(tmp_path):
    path = _write_toml(
        tmp_path,
        """\
        [overrides.risky-octal]
        ignore_files = ["playbook.yml"]
    """,
    )
    config = load_config(path)
    diag = _make_diagnostic(source_file=str(tmp_path / "playbook.yml"), rule_id="no-jinja-when")
    assert config.should_show(diag) is True


def test_should_show_with_warning_filter(tmp_path):
    filter_py = tmp_path / "filter.py"
    filter_py.write_text(
        textwrap.dedent("""\
        class _Filter:
            def should_show(self, diagnostic):
                return False
            def should_promote_to_error(self, diagnostic):
                return False

        def create_filter():
            return _Filter()
    """)
    )
    path = _write_toml(tmp_path, f'warning_filter = "{filter_py}"')
    config = load_config(path)
    diag = _make_diagnostic()
    assert config.should_show(diag) is False


def test_should_show_override_takes_precedence_over_filter(tmp_path):
    filter_py = tmp_path / "filter.py"
    filter_py.write_text(
        textwrap.dedent("""\
        class _Filter:
            def should_show(self, diagnostic):
                return True
            def should_promote_to_error(self, diagnostic):
                return False

        def create_filter():
            return _Filter()
    """)
    )
    toml_content = f"""\
        warning_filter = "{filter_py}"
        [overrides.no-jinja-when]
        ignore_files = ["playbook.yml"]
    """
    path = _write_toml(tmp_path, toml_content)
    config = load_config(path)
    diag = _make_diagnostic(source_file=str(tmp_path / "playbook.yml"))
    assert config.should_show(diag) is False


def test_resolver_with_filtered_lints():
    raw = [_mark_recursive({"debug": {"msg": "hi"}, "when": "{{ wrapped }}"})]
    task_defs = parse_tasks(raw, "(test)")

    resolver_all = PlayResolver(".", [], ALL_LINTS)
    _, diags_all = resolver_all.resolve(task_defs)
    assert any("remove the '{{ }}'" in d.message for d in diags_all)

    task_defs2 = parse_tasks([_mark_recursive({"debug": {"msg": "hi"}, "when": "{{ wrapped }}"})], "(test)")
    resolver_none = PlayResolver(".", [], [])
    _, diags_none = resolver_none.resolve(task_defs2)
    assert not any("remove the '{{ }}'" in d.message for d in diags_none)


def test_warning_filter_missing_should_promote_to_error(tmp_path):
    filter_py = tmp_path / "bad_filter.py"
    filter_py.write_text(
        textwrap.dedent("""\
        class _Filter:
            def should_show(self, diagnostic):
                return True

        def create_filter():
            return _Filter()
    """)
    )
    path = _write_toml(tmp_path, f'warning_filter = "{filter_py}"')
    with pytest.raises(ValueError, match="should_promote_to_error"):
        load_config(path)


def test_promote_to_error_config(tmp_path):
    path = _write_toml(
        tmp_path,
        """\
        [overrides.no-jinja-when]
        promote_to_error = true
    """,
    )
    config = load_config(path)
    diag = _make_diagnostic(rule_id="no-jinja-when")
    promoted = config.promote_diagnostic(diag)
    assert promoted.severity is Severity.ERROR
    assert promoted.rule.id == "no-jinja-when"


def test_promote_to_error_does_not_affect_other_rules(tmp_path):
    path = _write_toml(
        tmp_path,
        """\
        [overrides.no-jinja-when]
        promote_to_error = true
    """,
    )
    config = load_config(path)
    diag = _make_diagnostic(rule_id="risky-octal")
    promoted = config.promote_diagnostic(diag)
    assert promoted.severity is Severity.WARNING


def test_promote_to_error_noop_for_existing_errors():
    rule = Rule(id="parse-error", severity=Severity.ERROR, description="test")
    loc = TaskLocation(source_file="playbook.yml", task_module="debug")
    diag = Diagnostic(message="test", rule=rule, location=loc)
    promoted = DEFAULT_CONFIG.promote_diagnostic(diag)
    assert promoted is diag


def test_promote_to_error_via_warning_filter(tmp_path):
    filter_py = tmp_path / "filter.py"
    filter_py.write_text(
        textwrap.dedent("""\
        class _Filter:
            def should_show(self, diagnostic):
                return True
            def should_promote_to_error(self, diagnostic):
                return diagnostic.rule.id == "risky-octal"

        def create_filter():
            return _Filter()
    """)
    )
    path = _write_toml(tmp_path, f'warning_filter = "{filter_py}"')
    config = load_config(path)

    diag_promote = _make_diagnostic(rule_id="risky-octal")
    assert config.promote_diagnostic(diag_promote).severity is Severity.ERROR

    diag_keep = _make_diagnostic(rule_id="no-jinja-when")
    assert config.promote_diagnostic(diag_keep).severity is Severity.WARNING


def test_promote_then_filter(tmp_path):
    filter_py = tmp_path / "filter.py"
    filter_py.write_text(
        textwrap.dedent("""\
        from unsible.rule import Severity

        class _Filter:
            def should_show(self, diagnostic):
                return diagnostic.severity is not Severity.ERROR
            def should_promote_to_error(self, diagnostic):
                return diagnostic.rule.id == "risky-octal"

        def create_filter():
            return _Filter()
    """)
    )
    path = _write_toml(tmp_path, f'warning_filter = "{filter_py}"')
    config = load_config(path)

    diag = _make_diagnostic(rule_id="risky-octal")
    promoted = config.promote_diagnostic(diag)
    assert promoted.severity is Severity.ERROR
    assert config.should_show(promoted) is False


def test_promote_to_error_config_overrides_take_priority_over_filter(tmp_path):
    filter_py = tmp_path / "filter.py"
    filter_py.write_text(
        textwrap.dedent("""\
        class _Filter:
            def should_show(self, diagnostic):
                return True
            def should_promote_to_error(self, diagnostic):
                return False

        def create_filter():
            return _Filter()
    """)
    )
    toml_content = f"""\
        warning_filter = "{filter_py}"
        [overrides.no-jinja-when]
        promote_to_error = true
    """
    path = _write_toml(tmp_path, toml_content)
    config = load_config(path)
    diag = _make_diagnostic(rule_id="no-jinja-when")
    promoted = config.promote_diagnostic(diag)
    assert promoted.severity is Severity.ERROR


def test_list_lints_returns_all():
    result = list_lints()
    ids = [r[0] for r in result]
    assert "no-jinja-when" in ids
    assert "risky-octal" in ids
    assert "risky-file-permissions" in ids
    assert "key-order" in ids
    assert "jinja-set" in ids
    assert "handler-conflict" in ids
    assert "unknown-handler" in ids
    assert "unnotified-handler" in ids
    assert len(result) > len(LINT_REGISTRY)
