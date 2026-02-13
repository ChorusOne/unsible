from pathlib import Path

from tests.helpers import _mark_recursive
from unsible.lints import ALL_LINTS, lint_task
from unsible.lints.key_order import check as check_key_order
from unsible.lints.no_jinja_when import check as check_no_jinja_when
from unsible.lints.no_vars_access import RULE as NO_VARS_ACCESS_RULE
from unsible.lints.no_vars_access import check as check_no_vars_access
from unsible.lints.risky_file_permissions import check as check_risky_file_permissions
from unsible.lints.risky_octal import check as check_risky_octal
from unsible.marked_yaml import MarkedStr, load_yaml_file
from unsible.resolver import PlayResolver
from unsible.task_def import parse_task_def, parse_tasks


def _parse(raw: dict):
    raw = _mark_recursive(raw)
    # huh
    raw.setdefault(MarkedStr("_source_file", None, None), "(test)")
    return parse_task_def(raw)


def _parse_and_resolve(task_file: Path, playbook_dir: str | None = None, lints=None):
    if playbook_dir is None:
        playbook_dir = str(task_file.parent)
    task_dicts = load_yaml_file(task_file)
    source = str(task_file)
    task_defs = parse_tasks(task_dicts, source)
    resolver = PlayResolver(playbook_dir, [], lints or [])
    resolved, diagnostics = resolver.resolve(task_defs)
    return resolved, diagnostics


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
    assert "expected 'name' before" in warnings[0].message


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


def test_key_order_block_before_always():
    td = _parse(
        {
            "name": "test",
            "block": [{"debug": {"msg": "hi"}, "_source_file": "(test)"}],
            "always": [{"debug": {"msg": "bye"}, "_source_file": "(test)"}],
        }
    )
    warnings = check_key_order(td)
    assert warnings == []


def test_key_order_always_before_block_warns():
    td = _parse(
        {
            "name": "test",
            "always": [{"debug": {"msg": "bye"}, "_source_file": "(test)"}],
            "block": [{"debug": {"msg": "hi"}, "_source_file": "(test)"}],
        }
    )
    warnings = check_key_order(td)
    assert len(warnings) == 1
    assert "expected 'block' before 'always'" in warnings[0].message


def test_key_order_block_rescue_always():
    td = _parse(
        {
            "name": "test",
            "block": [{"debug": {"msg": "hi"}, "_source_file": "(test)"}],
            "rescue": [{"debug": {"msg": "err"}, "_source_file": "(test)"}],
            "always": [{"debug": {"msg": "bye"}, "_source_file": "(test)"}],
        }
    )
    warnings = check_key_order(td)
    assert warnings == []


def test_key_order_non_tail_after_block_warns():
    td = _parse({"name": "test", "block": [{"debug": {"msg": "hi"}, "_source_file": "(test)"}], "when": "true"})
    warnings = check_key_order(td)
    assert len(warnings) == 1
    assert "expected 'when' before 'block'" in warnings[0].message


def test_key_order_block_last_no_warn():
    td = _parse({"name": "test", "when": "true", "block": [{"debug": {"msg": "hi"}, "_source_file": "(test)"}]})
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
    assert any("expected 'name' before" in w.message for w in diagnostics)


def test_multiple_lints_from_parse_tasks():
    raw = [_mark_recursive({"copy": {"src": "a", "dest": "/b", "mode": 0o645}, "name": "test"})]
    task_defs = parse_tasks(raw, "(test)")
    resolver = PlayResolver(".", [], ALL_LINTS)
    _, diagnostics = resolver.resolve(task_defs)
    messages = [w.message for w in diagnostics]
    assert any("expected 'name' before" in m for m in messages)
    assert any("645" in m for m in messages)


def test_no_vars_access_warns_dot_notation(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- debug:\n    msg: '{{ vars.my_var }}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert len(warnings) == 1
    assert "vars.my_var" in warnings[0].message
    assert len(warnings[0].labels) == 1
    assert "here" in warnings[0].labels[0].text


def test_no_vars_access_warns_bracket_notation(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- debug:\n    msg: '{{ vars[\"my_var\"] }}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert len(warnings) == 1
    assert "vars.my_var" in warnings[0].message
    assert len(warnings[0].labels) == 1


def test_no_vars_access_no_warn_direct_variable(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- debug:\n    msg: '{{ my_var }}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert warnings == []


def test_no_vars_access_no_warn_no_templates(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- debug:\n    msg: hello\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert warnings == []


def test_no_vars_access_warns_nested_access(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- debug:\n    msg: '{{ vars.config.db_host }}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert len(warnings) == 1
    assert "vars.config.db_host" in warnings[0].message


def test_no_vars_access_multiple_args(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- copy:\n    src: '{{ vars.src_path }}'\n    dest: '{{ vars.dest_path }}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert len(warnings) == 1
    assert "vars.dest_path" in warnings[0].message
    assert "vars.src_path" in warnings[0].message
    assert len(warnings[0].labels) == 2


def test_no_vars_access_label_points_to_correct_column(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- user:\n    name: '{{ vars[\"USR_mev\"] }}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert len(warnings) == 1
    label = warnings[0].labels[0]
    source_line = task_file.read_text().splitlines()[label.line]
    highlighted = source_line[label.col : label.end_col]
    assert highlighted == 'vars["USR_mev"]'


def test_no_vars_access_in_template(tmp_path):
    templates_dir = tmp_path / "templates"
    templates_dir.mkdir()
    template_file = templates_dir / "test.j2"
    template_file.write_text("server {{ vars.hostname }}:{{ vars.port }}\n")

    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- template:\n    src: test.j2\n    dest: /etc/test.conf\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert len(warnings) == 1
    assert warnings[0].location.source_file == str(template_file)
    assert "vars.hostname" in warnings[0].message
    assert len(warnings[0].labels) >= 1


def test_no_vars_access_template_label_column(tmp_path):
    templates_dir = tmp_path / "templates"
    templates_dir.mkdir()
    template_file = templates_dir / "test.j2"
    template_file.write_text("prefix {{ vars.asd }} suffix\n")

    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- template:\n    src: test.j2\n    dest: /etc/test.conf\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert len(warnings) == 1
    label = warnings[0].labels[0]
    template_line = template_file.read_text().splitlines()[label.line]
    highlighted = template_line[label.col : label.end_col]
    assert highlighted == "vars.asd"


def test_no_vars_access_via_resolver(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- debug:\n    msg: '{{ vars.my_var }}'\n")
    _, diagnostics = _parse_and_resolve(task_file, lints=[check_no_vars_access])
    matching = [d for d in diagnostics if d.rule == NO_VARS_ACCESS_RULE]
    assert len(matching) == 1
