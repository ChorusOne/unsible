from pathlib import Path

from tests.helpers import _mark_recursive
from unsible.lints import ALL_LINTS, lint_task
from unsible.lints.complex_expression import RULE as COMPLEX_EXPRESSION_RULE
from unsible.lints.complex_expression import check as check_complex_expression
from unsible.lints.complex_expression import (
    expression_depth,
    expression_score,
    node_count,
)
from unsible.lints.key_order import check as check_key_order
from unsible.lints.no_jinja_when import check as check_no_jinja_when
from unsible.lints.no_register import check as check_no_register
from unsible.lints.no_vars_access import RULE as NO_VARS_ACCESS_RULE
from unsible.lints.no_vars_access import check as check_no_vars_access
from unsible.lints.risky_file_permissions import check as check_risky_file_permissions
from unsible.lints.risky_octal import check as check_risky_octal
from unsible.marked_yaml import load_yaml_file
from unsible.resolver import PlayResolver
from unsible.task_def import RawTask, parse_task_def, parse_tasks


def _parse(raw: dict):
    raw = _mark_recursive(raw)
    return parse_task_def(RawTask(raw, "(test)"))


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


def test_key_order_block_before_always():
    td = _parse(
        {
            "name": "test",
            "block": [{"debug": {"msg": "hi"}}],
            "always": [{"debug": {"msg": "bye"}}],
        }
    )
    warnings = check_key_order(td)
    assert warnings == []


def test_key_order_always_before_block_warns():
    td = _parse(
        {
            "name": "test",
            "always": [{"debug": {"msg": "bye"}}],
            "block": [{"debug": {"msg": "hi"}}],
        }
    )
    warnings = check_key_order(td)
    assert len(warnings) == 1
    assert "expected 'block' before 'always'" in warnings[0].message


def test_key_order_block_rescue_always():
    td = _parse(
        {
            "name": "test",
            "block": [{"debug": {"msg": "hi"}}],
            "rescue": [{"debug": {"msg": "err"}}],
            "always": [{"debug": {"msg": "bye"}}],
        }
    )
    warnings = check_key_order(td)
    assert warnings == []


def test_key_order_non_tail_after_block_warns():
    td = _parse({"name": "test", "block": [{"debug": {"msg": "hi"}}], "when": "true"})
    warnings = check_key_order(td)
    assert len(warnings) == 1
    assert "expected 'when' before 'block'" in warnings[0].message


def test_key_order_block_last_no_warn():
    td = _parse({"name": "test", "when": "true", "block": [{"debug": {"msg": "hi"}}]})
    warnings = check_key_order(td)
    assert warnings == []


def test_lint_task_recurses_into_blocks():
    raw = _mark_recursive(
        {
            "block": [
                {"debug": {"msg": "hi"}, "when": "{{ wrapped }}"},
            ],
        }
    )
    td = parse_task_def(RawTask(raw, "(test)"))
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


def test_no_vars_access_no_warn_bracket_name_with_dash(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- debug:\n    msg: '{{ vars[\"asd-qwe\"] }}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_no_vars_access(resolved[0])
    assert warnings == []


def test_no_vars_access_no_warn_bracket_name_with_dot(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- debug:\n    msg: '{{ vars[\"asd.qwe\"] }}'\n")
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


# --- complex-expression lint ---

from unsible.partial_evaluation import JINJA_ENV


def _parse_expr(expr: str):
    return JINJA_ENV.parse("{{ " + expr + " }}")


def test_complex_expression_score_simple():
    ast = _parse_expr("foo.bar == 'baz'")
    assert expression_score(ast) == 1


def test_complex_expression_score_boolean_logic():
    ast = _parse_expr("a is defined and b is defined and (a | int > 0 or b | int > 0)")
    assert expression_score(ast) >= 7


def test_complex_expression_depth_flat():
    ast = _parse_expr("a | default('x')")
    assert expression_depth(ast) < 5


def test_complex_expression_depth_getattr_chain_collapsed():
    ast = _parse_expr("ton.base_config.validator_config.nominator_pools")
    assert expression_depth(ast) <= 2


def test_complex_expression_depth_filter_chain():
    ast = _parse_expr("items | selectattr('enabled', 'equalto', true) | list | length > 0")
    depth = expression_depth(ast)
    assert depth == 4


def test_complex_expression_depth_deeply_nested():
    ast = _parse_expr("(a is defined and (a | selectattr('x', 'equalto', true) | list | length > 0)) or (b is defined)")
    assert expression_depth(ast) >= 6


def test_complex_expression_node_count_simple():
    ast = _parse_expr("foo")
    assert node_count(ast) < 20


def test_complex_expression_node_count_big_dict():
    ast = _parse_expr(
        "lookup('vault', path + '/secret', "
        "data={'key1': a + b + c, 'key2': d + e + f, 'key3': g + h + i}, "
        "token='' + tok)"
    )
    assert node_count(ast) >= 20


def test_complex_expression_no_warn_simple(tmp_path):
    task_file = tmp_path / "tasks.yml"
    task_file.write_text("- debug:\n    msg: '{{ foo.bar }}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_complex_expression(resolved[0])
    assert warnings == []


def test_complex_expression_warns_high_score(tmp_path):
    task_file = tmp_path / "tasks.yml"
    expr = "a is defined and b is defined and c is defined and (a | int > 0 or b | int > 0)"
    task_file.write_text(f"- debug:\n    msg: '{{{{ {expr} }}}}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_complex_expression(resolved[0])
    assert len(warnings) == 1
    assert warnings[0].rule == COMPLEX_EXPRESSION_RULE
    assert "score" in warnings[0].message


def test_complex_expression_label_points_to_key(tmp_path):
    task_file = tmp_path / "tasks.yml"
    expr = "a is defined and b is defined and c is defined and (a | int > 0 or b | int > 0)"
    task_file.write_text(f"- debug:\n    msg: '{{{{ {expr} }}}}'\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_complex_expression(resolved[0])
    assert len(warnings) == 1
    assert len(warnings[0].labels) == 1
    label = warnings[0].labels[0]
    source_lines = task_file.read_text().splitlines()
    highlighted = source_lines[label.line][label.col : label.end_col]
    assert highlighted == "msg"


def test_complex_expression_when_label_points_to_when_key(tmp_path):
    task_file = tmp_path / "tasks.yml"
    when = (
        "(a.b.c.d is defined and (a.b.c.d | selectattr('e', 'equalto', true) "
        "| list | length > 0)) or (a.b.c.e is defined)"
    )
    task_file.write_text(f"- debug:\n    msg: hi\n  when: >\n    {when}\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_complex_expression(resolved[0])
    assert len(warnings) == 1
    assert len(warnings[0].labels) >= 1
    label = warnings[0].labels[0]
    source_lines = task_file.read_text().splitlines()
    highlighted = source_lines[label.line][label.col : label.end_col]
    assert highlighted == "when"
    assert label.keep_lines > 0


def test_complex_expression_warns_high_node_count(tmp_path):
    task_file = tmp_path / "tasks.yml"
    yaml = (
        "- set_fact:\n"
        "    result: >-\n"
        "      {{ lookup('vault', path + '/secret',\n"
        "      data={'k1': a + b + c, 'k2': d + e + f, 'k3': g + h + i},\n"
        "      token='' + tok) }}\n"
    )
    task_file.write_text(yaml)
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_complex_expression(resolved[0])
    assert len(warnings) == 1
    assert "node count" in warnings[0].message
    assert len(warnings[0].labels) >= 1
    label = warnings[0].labels[0]
    source_lines = task_file.read_text().splitlines()
    highlighted = source_lines[label.line][label.col : label.end_col]
    assert highlighted == "result"
    assert label.keep_lines > 0


def test_complex_expression_warns_when_clause(tmp_path):
    task_file = tmp_path / "tasks.yml"
    when = (
        "(a.b.c.d is defined and (a.b.c.d | selectattr('e', 'equalto', true) "
        "| list | length > 0)) or (a.b.c.e is defined)"
    )
    task_file.write_text(f"- debug:\n    msg: hi\n  when: >\n    {when}\n")
    resolved, _ = _parse_and_resolve(task_file)
    warnings = check_complex_expression(resolved[0])
    assert len(warnings) == 1


# --- no-register lint ---


def test_no_register_warns_stat_without_register():
    td = _parse({"stat": {"path": "/tmp/foo"}})
    warnings = check_no_register(td)
    assert len(warnings) == 1
    assert "stat" in warnings[0].message
    assert "register" in warnings[0].message


def test_no_register_no_warn_stat_with_register():
    td = _parse({"stat": {"path": "/tmp/foo"}, "register": "st"})
    warnings = check_no_register(td)
    assert warnings == []


def test_no_register_warns_slurp_without_register():
    td = _parse({"slurp": {"src": "/tmp/foo"}})
    warnings = check_no_register(td)
    assert len(warnings) == 1
    assert "slurp" in warnings[0].message


def test_no_register_warns_find_without_register():
    td = _parse({"find": {"paths": "/tmp", "patterns": "*.log"}})
    warnings = check_no_register(td)
    assert len(warnings) == 1
    assert "find" in warnings[0].message


def test_no_register_no_warn_debug():
    td = _parse({"debug": {"msg": "hi"}})
    warnings = check_no_register(td)
    assert warnings == []
