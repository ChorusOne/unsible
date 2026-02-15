from tests.helpers import _mark_recursive, build_from_dicts, make_builder
from unsible import builtin_rules
from unsible.errors import Ok
from unsible.task_def import RawTask, parse_raw_handlers


def _warnings_for_rule(plan, rule):
    return [w for w in plan.warnings if w.rule == rule]


def test_unused_register_warns():
    builder = make_builder("localhost")
    tasks = [
        {"command": "echo hello", "register": "unused_result"},
        {"debug": {"msg": "no reference to the registered var"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 1
    assert "unused_result" in warnings[0].message
    assert warnings[0].data["var_name"] == "unused_result"


def test_used_register_no_warning():
    builder = make_builder("localhost")
    tasks = [
        {"command": "echo hello", "register": "cmd_result"},
        {"debug": {"msg": "{{ cmd_result.stdout }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_register_used_in_when_no_warning():
    builder = make_builder("localhost")
    tasks = [
        {"command": "echo hello", "register": "cmd_result"},
        {"debug": {"msg": "ok"}, "when": "cmd_result.rc == 0"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_unused_set_fact_warns():
    builder = make_builder("localhost")
    tasks = [
        {"set_fact": {"my_unused_fact": "some_value"}},
        {"debug": {"msg": "no reference to the fact"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 1
    assert "my_unused_fact" in warnings[0].message
    assert warnings[0].data["var_name"] == "my_unused_fact"


def test_used_set_fact_no_warning():
    builder = make_builder("localhost")
    tasks = [
        {"set_fact": {"my_fact": "hello"}},
        {"debug": {"msg": "{{ my_fact }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_multiple_unused_registers_warn():
    builder = make_builder("localhost")
    tasks = [
        {"command": "echo one", "register": "result1"},
        {"command": "echo two", "register": "result2"},
        {"debug": {"msg": "nothing"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 2
    names = {w.message for w in warnings}
    assert any("result1" in n for n in names)
    assert any("result2" in n for n in names)


def test_one_used_one_unused():
    builder = make_builder("localhost")
    tasks = [
        {"command": "echo one", "register": "used_result"},
        {"command": "echo two", "register": "unused_result"},
        {"debug": {"msg": "{{ used_result.stdout }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 1
    assert "unused_result" in warnings[0].message


def test_register_used_in_when_list_no_warning():
    builder = make_builder("localhost")
    tasks = [
        {"command": "echo hello", "register": "cmd_result"},
        {"debug": {"msg": "ok"}, "when": ["cmd_result.rc == 0", "true"]},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_set_fact_mixed_used_and_unused():
    builder = make_builder("localhost")
    tasks = [
        {"set_fact": {"used_fact": "hello", "unused_fact": "world"}},
        {"debug": {"msg": "{{ used_fact }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 1
    assert "unused_fact" in warnings[0].message


def test_register_used_in_loop_expression_no_warning():
    builder = make_builder("localhost")
    tasks = [
        {"set_fact": {"my_list": ["a", "b", "c"]}},
        {"debug": {"msg": "{{ item }}"}, "loop": "{{ my_list }}"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_skipped_task_register_not_flagged():
    host_vars = {"localhost": {"skip_it": False}}
    builder = make_builder("localhost", host_vars)
    tasks = [
        {"command": "echo hello", "register": "skipped_result", "when": "skip_it"},
        {"debug": {"msg": "nothing referencing skipped_result"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_set_fact_used_in_template_file_no_warning(tmp_path):
    template_file = tmp_path / "templates" / "config.j2"
    template_file.parent.mkdir()
    template_file.write_text("server_name={{ my_hostname }}")

    builder = make_builder("localhost", playbook_dir=str(tmp_path))
    tasks = [
        {"set_fact": {"my_hostname": "web01"}},
        {"template": {"src": "config.j2", "dest": "/etc/config"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_register_in_skipped_block_not_flagged():
    builder = make_builder("localhost", {"localhost": {}}, groups={"other_group": ["other_host"]})
    tasks = [
        {
            "when": "inventory_hostname in groups.other_group",
            "block": [
                {"find": {"paths": "/tmp", "file_type": "directory"}, "register": "dirs_to_delete"},
                {"file": {"path": "{{ item.path }}", "state": "absent"}, "loop": "{{ dirs_to_delete.files }}"},
            ],
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_register_used_in_same_block_no_warning():
    builder = make_builder("localhost", {"localhost": {}}, groups={"other_group": ["localhost"]})
    tasks = [
        {
            "when": "inventory_hostname in groups.other_group",
            "block": [
                {"find": {"paths": "/tmp", "file_type": "directory"}, "register": "dirs_to_delete"},
                {"file": {"path": "{{ item.path }}", "state": "absent"}, "loop": "{{ dirs_to_delete.files }}"},
            ],
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_set_fact_unused_despite_template_file_warns(tmp_path):
    template_file = tmp_path / "templates" / "config.j2"
    template_file.parent.mkdir()
    template_file.write_text("static content only")

    builder = make_builder("localhost", playbook_dir=str(tmp_path))
    tasks = [
        {"set_fact": {"unused_var": "hello"}},
        {"template": {"src": "config.j2", "dest": "/etc/config"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 1
    assert "unused_var" in warnings[0].message


def test_register_used_in_failed_when_no_warning():
    builder = make_builder("localhost")
    tasks = [
        {"command": "echo hello", "register": "cmd_result"},
        {"command": "echo world", "failed_when": "cmd_result.rc != 0"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_register_used_in_changed_when_no_warning():
    builder = make_builder("localhost")
    tasks = [
        {"command": "echo hello", "register": "cmd_result"},
        {"command": "echo world", "changed_when": "cmd_result.stdout == 'hello'"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_register_used_in_until_no_warning():
    builder = make_builder("localhost")
    tasks = [
        {"command": "echo hello", "register": "cmd_result"},
        {"command": "echo world", "until": "cmd_result.rc == 0"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def _make_handlers(handler_dicts):
    raw_tasks = [RawTask(_mark_recursive(h), "(test)", None) for h in handler_dicts]
    return parse_raw_handlers(raw_tasks)


def test_set_fact_used_in_handler_loop_no_warning():
    handlers = _make_handlers(
        [
            {
                "name": "restart units",
                "systemd": {"name": "{{ item }}", "state": "restarted"},
                "loop": "{{ changed_units }}",
                "when": "changed_units | length > 0",
            },
        ]
    )
    builder = make_builder("localhost", play_handlers=handlers)
    tasks = [
        {"set_fact": {"changed_units": ["nginx", "redis"]}},
        {"debug": {"msg": "done"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_set_fact_unused_despite_handler_warns():
    handlers = _make_handlers(
        [
            {
                "name": "restart nginx",
                "systemd": {"name": "nginx", "state": "restarted"},
            },
        ]
    )
    builder = make_builder("localhost", play_handlers=handlers)
    tasks = [
        {"set_fact": {"unused_var": "hello"}},
        {"debug": {"msg": "done"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 1
    assert "unused_var" in warnings[0].message


def test_set_fact_used_via_vars_access_no_warning():
    builder = make_builder("localhost")
    tasks = [
        {"set_fact": {"my_var": "hello"}},
        {"debug": {"msg": '{{ vars["my_var"] }}'}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_set_fact_used_in_role_handler_no_warning(tmp_path):
    roles_dir = tmp_path / "roles" / "myrole"
    (roles_dir / "tasks").mkdir(parents=True)
    (roles_dir / "handlers").mkdir(parents=True)
    (roles_dir / "tasks" / "main.yml").write_text(
        "- name: gather units\n"
        "  set_fact:\n"
        "    changed_units:\n"
        "      - nginx\n"
        "      - redis\n"
        "  notify: restart changed units\n"
    )
    (roles_dir / "handlers" / "main.yml").write_text(
        "- name: restart changed units\n"
        "  systemd:\n"
        '    name: "{{ item }}"\n'
        "    state: restarted\n"
        '  loop: "{{ changed_units }}"\n'
        "  when: changed_units | length > 0\n"
    )

    builder = make_builder("localhost", playbook_dir=str(tmp_path))
    tasks = [{"include_role": {"name": "myrole"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_set_fact_used_in_lookup_template_no_warning(tmp_path):
    template_file = tmp_path / "templates" / "config.j2"
    template_file.parent.mkdir()
    template_file.write_text("server={{ my_server }}")

    builder = make_builder(
        "localhost",
        playbook_dir=str(tmp_path),
        safe_lookup_plugins=frozenset({"template"}),
    )
    tasks = [
        {"set_fact": {"my_server": "web01"}},
        {"debug": {"msg": "{{ lookup('template', 'config.j2') }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0


def test_dynamic_template_src_no_false_positive(tmp_path):
    template_file = tmp_path / "templates" / "myprefix_mysuffix.j2"
    template_file.parent.mkdir()
    template_file.write_text("content here")

    builder = make_builder("localhost", playbook_dir=str(tmp_path))
    tasks = [
        {"set_fact": {"prefix": "myprefix", "suffix": "mysuffix"}},
        {"template": {"src": "{{ prefix ~ '_' ~ suffix }}.j2", "dest": "/etc/config"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    warnings = _warnings_for_rule(result.value, builtin_rules.UNUSED_REGISTERED_VAR)
    assert len(warnings) == 0
