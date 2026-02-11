from tests.helpers import _mark_recursive
from unsible.lints import ALL_LINTS, lint_task
from unsible.lints.key_order import check as check_key_order
from unsible.lints.no_jinja_when import check as check_no_jinja_when
from unsible.lints.risky_file_permissions import check as check_risky_file_permissions
from unsible.lints.risky_octal import check as check_risky_octal
from unsible.marked_yaml import MarkedStr
from unsible.resolver import PlayResolver
from unsible.task_def import parse_task_def, parse_tasks


def _parse(raw: dict):
    raw = _mark_recursive(raw)
    raw.setdefault(MarkedStr("_source_file", None), "(test)")
    return parse_task_def(raw)


def test_no_jinja_when_warns_on_wrapped_string():
    td = _parse({"debug": {"msg": "hi"}, "when": "{{ some_var }}"})
    warnings = check_no_jinja_when(td)
    assert len(warnings) == 1
    assert "remove the '{{ }}'" in warnings[0].message


def test_no_jinja_when_warns_on_wrapped_in_list():
    td = _parse({"debug": {"msg": "hi"}, "when": ["x == 1", "{{ y }}"]})
    warnings = check_no_jinja_when(td)
    assert len(warnings) == 1


def test_no_jinja_when_no_warn_plain_expression():
    td = _parse({"debug": {"msg": "hi"}, "when": "some_var is defined"})
    warnings = check_no_jinja_when(td)
    assert warnings == []


def test_no_jinja_when_no_warn_no_when():
    td = _parse({"debug": {"msg": "hi"}})
    warnings = check_no_jinja_when(td)
    assert warnings == []


def test_risky_octal_warns_on_int_mode():
    td = _parse({"file": {"path": "/tmp/x", "mode": 0o655}})
    warnings = check_risky_octal(td)
    assert len(warnings) == 1
    assert "'655'" in warnings[0].message


def test_risky_octal_no_warn_string_mode():
    td = _parse({"file": {"path": "/tmp/x", "mode": "0644"}})
    warnings = check_risky_octal(td)
    assert warnings == []


def test_risky_octal_no_warn_non_module():
    td = _parse({"debug": {"msg": "hi"}})
    warnings = check_risky_octal(td)
    assert warnings == []


def test_risky_file_permissions_warns_copy_no_mode():
    td = _parse({"copy": {"src": "a", "dest": "/b"}})
    warnings = check_risky_file_permissions(td)
    assert len(warnings) == 1
    assert "'copy'" in warnings[0].message


def test_risky_file_permissions_no_warn_copy_with_mode():
    td = _parse({"copy": {"src": "a", "dest": "/b", "mode": "0644"}})
    warnings = check_risky_file_permissions(td)
    assert warnings == []


def test_risky_file_permissions_warns_template_no_mode():
    td = _parse({"template": {"src": "a.j2", "dest": "/b"}})
    warnings = check_risky_file_permissions(td)
    assert len(warnings) == 1


def test_risky_file_permissions_warns_file_state_directory():
    td = _parse({"file": {"path": "/tmp/x", "state": "directory"}})
    warnings = check_risky_file_permissions(td)
    assert len(warnings) == 1


def test_risky_file_permissions_no_warn_file_state_absent():
    td = _parse({"file": {"path": "/tmp/x", "state": "absent"}})
    warnings = check_risky_file_permissions(td)
    assert warnings == []


def test_risky_file_permissions_no_warn_file_state_link():
    td = _parse({"file": {"path": "/tmp/x", "state": "link", "src": "/a"}})
    warnings = check_risky_file_permissions(td)
    assert warnings == []


def test_risky_file_permissions_warns_file_default_state():
    td = _parse({"file": {"path": "/tmp/x"}})
    warnings = check_risky_file_permissions(td)
    assert len(warnings) == 1


def test_risky_file_permissions_warns_lineinfile_create():
    td = _parse({"lineinfile": {"path": "/tmp/x", "line": "foo", "create": True}})
    warnings = check_risky_file_permissions(td)
    assert len(warnings) == 1
    assert "lineinfile" in warnings[0].message


def test_risky_file_permissions_no_warn_lineinfile_no_create():
    td = _parse({"lineinfile": {"path": "/tmp/x", "line": "foo"}})
    warnings = check_risky_file_permissions(td)
    assert warnings == []


def test_risky_file_permissions_no_warn_unrelated_module():
    td = _parse({"command": "ls"})
    warnings = check_risky_file_permissions(td)
    assert warnings == []


def test_key_order_warns_name_not_first():
    td = _parse({"debug": {"msg": "hi"}, "name": "test task"})
    warnings = check_key_order(td)
    assert len(warnings) == 1
    assert "'name' should be the first key" in warnings[0].message


def test_key_order_no_warn_name_first():
    td = _parse({"name": "test task", "debug": {"msg": "hi"}})
    warnings = check_key_order(td)
    assert warnings == []


def test_key_order_no_warn_no_name():
    td = _parse({"debug": {"msg": "hi"}})
    warnings = check_key_order(td)
    assert warnings == []


def test_key_order_skips_underscore_prefixed_keys():
    td = _parse({"_source_file": "(test)", "name": "test", "debug": {"msg": "hi"}})
    warnings = check_key_order(td)
    assert warnings == []


def test_lint_task_recurses_into_blocks():
    raw = _mark_recursive(
        {
            "block": [
                {"debug": {"msg": "hi"}, "when": "{{ wrapped }}", "_source_file": "(test)"},
            ],
            "_source_file": "(test)",
        }
    )
    td = parse_task_def(raw)
    warnings = lint_task(td)
    assert any("remove the '{{ }}'" in w.message for w in warnings)


def test_lint_warnings_from_parse_tasks():
    raw = [_mark_recursive({"debug": {"msg": "hi"}, "name": "test"})]
    task_defs = parse_tasks(raw, "(test)")
    resolver = PlayResolver(".", [], ALL_LINTS)
    _, diagnostics = resolver.resolve(task_defs)
    assert any("'name' should be the first key" in w.message for w in diagnostics)


def test_multiple_lints_from_parse_tasks():
    raw = [_mark_recursive({"copy": {"src": "a", "dest": "/b", "mode": 0o645}, "name": "test"})]
    task_defs = parse_tasks(raw, "(test)")
    resolver = PlayResolver(".", [], ALL_LINTS)
    _, diagnostics = resolver.resolve(task_defs)
    messages = [w.message for w in diagnostics]
    assert any("'name' should be the first key" in m for m in messages)
    assert any("645" in m for m in messages)
