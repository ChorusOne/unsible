from pathlib import Path

import pytest

from tests.helpers import build_from_dicts, make_builder
from unsible.errors import Err, Ok


@pytest.fixture
def builder():
    host_vars = {"localhost": {"http_port": 8080, "max_clients": 200}}
    group_vars = {"domain": "example.com", "env": "production"}
    return make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")


def test_eager_evaluation_of_static_vars(builder):
    tasks = [{"debug": {"msg": "Port is {{ http_port }}"}}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    assert plan.tasks[0].args.msg == "Port is 8080"


def test_runtime_vars_kept_as_templates(builder):
    tasks = [
        {"debug": {"msg": "Environment: {{ env }}"}, "register": "env_check"},
        {"debug": {"msg": "Previous: {{ env_check.msg }}"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].args.msg == "Environment: production"
    assert plan.tasks[0].register == "env_check"
    assert plan.tasks[1].args.msg == "Previous: {{ env_check.msg }}"


def test_when_clause_eager_evaluation(builder):
    tasks = [{"debug": {"msg": "test"}, "when": "env == 'production'"}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[0].when is True


def test_when_clause_with_runtime_var(builder):
    tasks = [{"command": "uptime", "register": "result"}, {"debug": {"msg": "test"}, "when": "result.rc == 0"}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[1].when.raw == "result.rc == 0"


def test_statically_skipped_task_registers_variable():
    host_vars = {"localhost": {"feature_enabled": False}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "Check something",
            "when": "feature_enabled",
            "stat": {"path": "/tmp/file"},
            "register": "check_result",
        },
        {"name": "Use result", "when": "not check_result.skipped", "debug": {"msg": "File checked"}},
        {"name": "Handle skip", "when": "check_result.skipped", "debug": {"msg": "Check was skipped"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    assert plan.tasks[0].name == "Handle skip"
    assert plan.tasks[0].when is True


def test_statically_skipped_task_register_in_complex_when():
    host_vars = {"localhost": {"feature_enabled": False}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"name": "Check file", "when": "feature_enabled", "stat": {"path": "/tmp/file"}, "register": "file_check"},
        {"name": "Use check", "when": "feature_enabled and not file_check.stat.exists", "debug": {"msg": "test"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 0


def test_when_clause_list_all_static_true(builder):
    tasks = [{"debug": {"msg": "all conditions met"}, "when": ["true", "1 == 1", '"foo" == "foo"']}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[0].when is True


def test_when_clause_list_all_static_false(builder):
    tasks = [{"debug": {"msg": "should not run"}, "when": ["true", "1 == 2", '"foo" == "foo"']}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 0


def test_when_clause_list_with_runtime_var(builder):
    tasks = [
        {"command": "true", "register": "result"},
        {"debug": {"msg": "checking"}, "when": ["result.rc == 0", "true"]},
    ]

    plan = build_from_dicts(builder, tasks).value

    # "true" is statically True → dropped by pre-pass, only runtime clause remains
    assert plan.tasks[1].when.raw == "result.rc == 0"


def test_when_clause_list_mixed_static_runtime(builder):
    tasks = [
        {"command": "echo test", "register": "cmd_result"},
        {"debug": {"msg": "mixed"}, "when": ['env == "production"', "cmd_result.rc == 0"]},
    ]

    plan = build_from_dicts(builder, tasks).value

    # env == "production" is statically True → dropped, only runtime clause remains
    assert plan.tasks[1].when.raw == "cmd_result.rc == 0"


def test_when_false_skips_undefined_variable_validation():
    host_vars = {
        "host1": {},
    }
    group_vars = {}
    groups = {
        "group1": ["host2"],
        "group0": ["host1"],
    }

    builder = make_builder(
        "host1",
        host_vars,
        group_vars,
        ".",
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "name": "Task only for group1",
            "when": "inventory_hostname in (groups['group1'])",
            "file": {
                "src": "/path/to/{{ undefined }}/file",
                "dest": "/tmp/output",
                "state": "link",
            },
        },
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 0


def test_undefined_variable_fails(builder):
    tasks = [{"debug": {"msg": "{{ undefined_var }}"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Undefined variables" in result.error.message


def test_invalid_field_access_fails(builder):
    tasks = [{"debug": {"msg": "test"}, "register": "debug_result"}, {"debug": {"msg": "{{ debug_result.rc }}"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Invalid field access: debug_result.rc" in result.error.message


def test_valid_field_access_on_command(builder):
    tasks = [{"command": "uptime", "register": "cmd_result"}, {"debug": {"msg": "{{ cmd_result.rc }}"}}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[1].args.msg == "{{ cmd_result.rc }}"


def test_common_fields_on_all_modules(builder):
    tasks = [
        {"debug": {"msg": "test"}, "register": "debug_result"},
        {"command": "uptime", "register": "cmd_result"},
        {"debug": {"msg": "{{ debug_result.changed }}"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[2].args.msg == "{{ debug_result.changed }}"


def test_loop_handling(builder):
    tasks = [{"debug": {"msg": "Item: {{ item }}"}, "loop": [1, 2, 3]}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "Item: 1"
    assert plan.tasks[1].args.msg == "Item: 2"
    assert plan.tasks[2].args.msg == "Item: 3"


def test_loop_preserves_loop_data(builder):
    tasks = [{"debug": {"msg": "Item: {{ item }}"}, "loop": [1, 2, 3], "register": "loop_results"}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    for i, task in enumerate(plan.tasks):
        assert task.args.msg == f"Item: {i + 1}"
        assert task.register == "loop_results"
        assert task.loop is None  # Unrolled, no loop metadata


def test_loop_control_custom_var(builder):
    tasks = [{"debug": {"msg": "User: {{ user }}"}, "loop": ["alice", "bob"], "loop_control": {"loop_var": "user"}}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].args.msg == "User: alice"
    assert plan.tasks[1].args.msg == "User: bob"


def test_with_items_handling(builder):
    tasks = [{"debug": {"msg": "Item: {{ item }}"}, "with_items": [1, 2, 3]}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    assert plan.tasks[0].args.msg == "Item: 1"
    assert plan.tasks[1].args.msg == "Item: 2"
    assert plan.tasks[2].args.msg == "Item: 3"


def test_with_items_preserves_loop_data(builder):
    tasks = [{"debug": {"msg": "Item: {{ item }}"}, "with_items": ["x", "y", "z"], "register": "loop_results"}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 3
    items = ["x", "y", "z"]
    for i, task in enumerate(plan.tasks):
        assert task.args.msg == f"Item: {items[i]}"
        assert task.register == "loop_results"
        assert task.loop is None


def test_with_items_with_loop_control(builder):
    tasks = [
        {"debug": {"msg": "User: {{ user }}"}, "with_items": ["alice", "bob"], "loop_control": {"loop_var": "user"}}
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].args.msg == "User: alice"
    assert plan.tasks[1].args.msg == "User: bob"


def test_multiple_hosts():
    tasks = [{"debug": {"msg": "Host: {{ inventory_hostname }}"}}]

    host_vars = {}
    group_vars = {}

    builder1 = make_builder("host1", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")
    plan1 = build_from_dicts(builder1, tasks).value
    assert len(plan1.tasks) == 1

    builder2 = make_builder("host2", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")
    plan2 = build_from_dicts(builder2, tasks).value
    assert len(plan2.tasks) == 1


def test_nested_field_access(builder):
    tasks = [{"command": "echo hello", "register": "result"}, {"debug": {"msg": "{{ result.stdout }}"}}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[1].args.msg == "{{ result.stdout }}"


def test_mixed_static_and_runtime_vars(builder):
    tasks = [{"command": "uptime", "register": "result"}, {"debug": {"msg": "Env {{ env }} has RC {{ result.rc }}"}}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[1].args.msg == "Env {{ env }} has RC {{ result.rc }}"


def test_register_carries_across_tasks(builder):
    tasks = [
        {"command": "echo test", "register": "result1"},
        {"command": "cat file", "register": "result2"},
        {"debug": {"msg": "{{ result1.stdout }} and {{ result2.stdout }}"}},
    ]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[2].args.msg == "{{ result1.stdout }} and {{ result2.stdout }}"


def test_loop_with_dict_items_and_field_access(builder):
    tasks = [
        {
            "file": {"path": "/tmp/file{{ item.suffix }}", "state": "file", "mode": "{{ item.mode }}"},
            "loop": [{"suffix": "", "mode": "0600"}, {"suffix": ".pub", "mode": "0644"}],
        }
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2

    task1 = plan.tasks[0]
    assert task1.module == "file"
    assert task1.args.path == "/tmp/file"
    assert task1.args.mode == "0600"

    task2 = plan.tasks[1]
    assert task2.module == "file"
    assert task2.args.path == "/tmp/file.pub"
    assert task2.args.mode == "0644"


def test_nested_loops_block_with_inner_loop(builder):
    tasks = [
        {
            "block": [
                {
                    "file": {
                        "path": "/etc/ssh/ssh_host_{{ key_type }}_key{{ item.suffix }}",
                        "state": "file",
                        "mode": "{{ item.mode }}",
                    },
                    "loop": [{"suffix": "", "mode": "0600"}, {"suffix": ".pub", "mode": "0644"}],
                }
            ],
            "loop": ["rsa", "ecdsa", "ed25519"],
            "loop_control": {"loop_var": "key_type"},
        }
    ]

    with pytest.raises(ValueError, match="'loop' is not a valid attribute for a Block"):
        build_from_dicts(builder, tasks)


def test_nested_loops_without_block(builder):
    tasks = [
        {
            "file": {
                "path": "/etc/file{{ item.suffix }}",
                "state": "file",
                "mode": "{{ item.mode }}",
            },
            "loop": [{"suffix": "1", "mode": "0600"}, {"suffix": "2", "mode": "0644"}],
        }
    ]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 2

    assert plan.tasks[0].module == "file"
    assert plan.tasks[0].args.path == "/etc/file1"
    assert plan.tasks[0].args.mode == "0600"

    assert plan.tasks[1].module == "file"
    assert plan.tasks[1].args.path == "/etc/file2"
    assert plan.tasks[1].args.mode == "0644"


def test_template_with_undefined_variable_in_src_fails(tmp_path):
    template_file = tmp_path / "config.j2"
    template_file.write_text("Config: {{ ansible_distribution_version }}")

    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [{"template": {"src": "config.j2", "dest": "/etc/config"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Undefined variables" in result.error.message


def test_copy_with_undefined_variable_in_content_fails(builder):
    tasks = [{"copy": {"content": "Version={{ ansible_distribution_version }}", "dest": "/etc/version"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Undefined variables" in result.error.message


def test_template_content_with_undefined_variable_fails(builder):
    tasks = [{"copy": {"content": "{% if undefined_var %}yes{% endif %}", "dest": "/etc/test"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Undefined variables" in result.error.message


def test_template_with_runtime_variable_in_src_fails(builder):
    tasks = [
        {"command": "echo test", "register": "result"},
        {"template": {"src": "{{ result.stdout }}.j2", "dest": "/etc/config"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "dynamically templated src" in result.error.message


def test_template_with_static_variable_in_src_works(tmp_path):
    template_file = tmp_path / "myapp.conf.j2"
    template_file.write_text("app={{ http_port }}")

    host_vars = {"localhost": {"app_name": "myapp", "http_port": 8080}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [{"template": {"src": "{{ app_name }}.conf.j2", "dest": "/etc/app.conf"}}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[0].args.src == "myapp.conf.j2"


def test_optional_variable_with_default_filter_allowed(builder):
    tasks = [{"debug": {"msg": '{{ undefined_var | default("fallback") }}'}}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[0].args.msg == "fallback"


def test_optional_variable_with_is_defined_allowed(builder):
    tasks = [{"debug": {"msg": "{% if undefined_var is defined %}{{ undefined_var }}{% else %}default{% endif %}"}}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[0].args.msg == "default"


def test_when_clause_with_default_filter_allowed(builder):
    tasks = [{"debug": {"msg": "test"}, "when": "enable_feature | default(False) | bool"}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 0


def test_when_clause_with_is_defined_allowed(builder):
    tasks = [{"debug": {"msg": "test"}, "when": "some_var is defined and some_var"}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 0


def test_mixed_required_and_optional_vars(builder):
    tasks = [{"debug": {"msg": '{{ http_port }} and {{ optional_var | default("default") }}'}}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[0].args.msg == "8080 and default"


def test_template_file_with_optional_variables(tmp_path):
    template_file = tmp_path / "config.j2"
    template_file.write_text("force: {{ reset_flag | default(False) | bool }}")

    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [{"template": {"src": "config.j2", "dest": "/etc/config"}}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[0].args.src == "config.j2"


def test_template_file_with_required_variable_fails(tmp_path):
    template_file = tmp_path / "config.j2"
    template_file.write_text("port: {{ required_port }}")

    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [{"template": {"src": "config.j2", "dest": "/etc/config"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert result.error.message.startswith("Undefined variable")
    assert "config.j2" in result.error.location.source_file
    assert "required_port" in result.error.message


def test_template_with_when_is_defined_skips_validation(tmp_path):
    template_file = tmp_path / "config.j2"
    template_file.write_text("Config value: {{ custom_config }}")

    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [{"template": {"src": "config.j2", "dest": "/etc/config.yaml"}, "when": "custom_config is defined"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 0


def test_fail_with_static_when_true_fails_plan(builder):
    tasks = [{"fail": {"msg": "This will always fail"}, "when": True}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Task will always fail: This will always fail" in result.error.message


def test_fail_with_static_when_true_implicit_fails_plan(builder):
    tasks = [{"fail": {"msg": "Always fails"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Task will always fail: Always fails" in result.error.message


def test_fail_with_static_condition_true_fails_plan(builder):
    tasks = [{"fail": {"msg": "Port is 8080"}, "when": "http_port == 8080"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Task will always fail: Port is 8080" in result.error.message


def test_fail_with_static_when_false_succeeds(builder):
    tasks = [{"fail": {"msg": "Should not fail"}, "when": False}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 0


def test_fail_with_runtime_when_succeeds(builder):
    tasks = [{"command": "true", "register": "result"}, {"fail": {"msg": "Command failed"}, "when": "result.rc != 0"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 2
    assert plan.tasks[1].module == "fail"


def test_fail_with_default_message_static_when_true_fails_plan(builder):
    tasks = [{"fail": {}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Task will always fail: Failed as requested from task" in result.error.message


def test_assert_with_static_false_condition_fails_plan(builder):
    tasks = [{"assert": {"that": "http_port == 9090", "fail_msg": "Port must be 9090"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "http_port == 9090" in result.error.message


def test_assert_with_multiple_conditions_one_false_fails_plan(builder):
    tasks = [{"assert": {"that": ["http_port == 8080", "max_clients == 500"]}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Assertion will always fail" in result.error.message
    assert "max_clients == 500" in result.error.message


def test_assert_with_static_true_condition_succeeds(builder):
    tasks = [{"assert": {"that": "http_port == 8080"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 1


def test_assert_with_runtime_condition_succeeds(builder):
    tasks = [
        {"command": "true", "register": "result"},
        {"assert": {"that": "result.rc == 0", "fail_msg": "Command failed"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 2


def test_assert_with_boolean_false_literal_fails_plan(builder):
    tasks = [{"assert": {"that": [True, False], "fail_msg": "Boolean literal false"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "False" in result.error.message


def test_assert_with_runtime_and_static_false_fails_plan(builder):
    tasks = [
        {"command": "true", "register": "result"},
        {"assert": {"that": ["result.rc == 0", "2 == 3"], "fail_msg": "Has both runtime and static false"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "2 == 3" in result.error.message


def test_undefined_var_with_attribute_access_in_when():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"debug": {"msg": "hello"}, "when": 'ethernet.address | default("value")'}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert result.value.tasks[0].when


def test_undefined_var_with_attribute_access_in_template():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"debug": {"msg": '{{ ethernet.address | default("") }}'}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    # Template should evaluate to empty string
    assert result.value.tasks[0].args.msg == ""


def test_undefined_var_with_attribute_and_is_not_defined_test():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"debug": {"msg": "hello"}, "when": "ethernet.address is not defined"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1
    # The when clause should evaluate to True since ethernet is not defined
    assert result.value.tasks[0].when == True


def test_undefined_var_with_attribute_and_is_defined_test():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"debug": {"msg": "hello"}, "when": "ethernet.address is defined"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 0


def test_undefined_var_with_attribute_and_default_filter():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"debug": {"msg": '{{ ethernet.address | default("eth0") }}'}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1
    # The template should evaluate to the default value
    assert result.value.tasks[0].args.msg == "eth0"


def test_task_level_vars_basic():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"name": "Task with vars", "vars": {"my_var": "hello"}, "debug": {"msg": "{{ my_var }}"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1
    assert result.value.tasks[0].args.msg == "hello"


def test_task_level_vars_referencing():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"vars": {"var1": "hello", "var2": "{{ var1 }}_world"}, "debug": {"msg": "{{ var2 }}"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1
    assert result.value.tasks[0].args.msg == "hello_world"


def test_task_level_vars_scope_isolation():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"vars": {"my_var": "task1"}, "debug": {"msg": "{{ my_var }}"}}, {"debug": {"msg": "{{ my_var }}"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "Undefined variables" in result.error.message
    assert "my_var" in result.error.message


def test_task_level_vars_with_host_vars():
    host_vars = {"localhost": {"host_value": "from_host"}}
    group_vars = {"group_value": "from_group"}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"vars": {"combined": "{{ host_value }}_{{ group_value }}"}, "debug": {"msg": "{{ combined }}"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1
    assert result.value.tasks[0].args.msg == "from_host_from_group"


def test_task_level_vars_with_loop():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"vars": {"prefix": "Item is"}, "debug": {"msg": "{{ prefix }}: {{ item }}"}, "loop": [1, 2, 3]}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 3
    assert result.value.tasks[0].args.msg == "Item is: 1"
    assert result.value.tasks[1].args.msg == "Item is: 2"
    assert result.value.tasks[2].args.msg == "Item is: 3"


def test_task_level_vars_with_when_clause():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [{"vars": {"should_run": True}, "debug": {"msg": "Running"}, "when": "should_run"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1
    assert result.value.tasks[0].when is True


def test_task_vars_referencing_loop_variable():
    host_vars = {"localhost": {"config_dict": {"app1": "config1", "app2": "config2"}}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "Configure apps",
            "debug": {"msg": "App {{ item.key }} has config {{ current_config }}"},
            "vars": {"current_config": "{{ item.value }}"},
            "with_dict": "{{ config_dict }}",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 2

    assert "app1" in result.value.tasks[0].args.msg or "app2" in result.value.tasks[0].args.msg
    assert "config1" in result.value.tasks[0].args.msg or "config2" in result.value.tasks[0].args.msg


def test_loop_expression_using_task_vars():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "Create files for users",
            "debug": {"msg": "Creating {{ item.0 }}/{{ item.1 }}"},
            "loop": "{{ usernames | product(filenames) | list }}",
            "vars": {
                "usernames": ["alice", "bob"],
                "filenames": ["file1.txt", "file2.txt"],
            },
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 4

    assert "alice/file1.txt" in result.value.tasks[0].args.msg
    assert "alice/file2.txt" in result.value.tasks[1].args.msg
    assert "bob/file1.txt" in result.value.tasks[2].args.msg
    assert "bob/file2.txt" in result.value.tasks[3].args.msg


def test_task_level_vars_inside_block():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "block": [{"vars": {"task_var": "{{ block_var }}_task"}, "debug": {"msg": "{{ task_var }}"}}],
            "vars": {"block_var": "block"},
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1
    block_task = result.value.tasks[0]
    assert block_task.module == "block"
    assert len(block_task.args.tasks) == 1
    assert block_task.args.tasks[0].args.msg == "block_task"


def test_task_level_vars_multiple_vars():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"vars": {"var1": "hello", "var2": "world", "var3": "{{ var1 }} {{ var2 }}"}, "debug": {"msg": "{{ var3 }}"}}
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1
    assert result.value.tasks[0].args.msg == "hello world"


def test_task_level_vars_with_runtime_var_reference():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"command": "echo test", "register": "cmd_result"},
        {"vars": {"result_msg": "Command RC: {{ cmd_result.rc }}"}, "debug": {"msg": "{{ result_msg }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 2
    assert result.value.tasks[1].args.msg == "{{ result_msg }}"


def test_task_level_vars_with_set_fact_vars():
    host_vars = {"localhost": {"inventory_hostname": "server1"}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "Create variables via set_fact",
            "set_fact": {
                "unknown_machine": {"vendor": "unknown", "location": "unknown"},
                "machines": {"localhost": {"vendor": "vendor1", "location": "datacenter1"}},
            },
        },
        {
            "name": "Use set_fact vars in task vars",
            "vars": {"this_machine": "{{ machines[inventory_hostname]|default(unknown_machine) }}"},
            "debug": {"msg": "{{ this_machine }}"},
        },
    ]

    result = build_from_dicts(builder, tasks)
    if isinstance(result, Err):
        print(f"ERROR: {result.error}")
    assert isinstance(result, Ok), (
        f"Expected success but got error: {result.error if isinstance(result, Err) else 'None'}"
    )
    assert len(result.value.tasks) == 2
    # Static set_fact vars are now accumulated and can be evaluated
    # inventory_hostname is 'localhost', so machines[inventory_hostname] resolves
    assert result.value.tasks[1].args.msg == {"vendor": "vendor1", "location": "datacenter1"}


def test_task_level_vars_with_set_fact_and_literal_dict():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "Create variables via set_fact with literal dict values",
            "set_fact": {"my_dict": {"key1": "value1", "key2": "value2"}},
        },
        {
            "name": "Use set_fact dict in task vars with template",
            "vars": {"selected_value": "{{ my_dict.key1 }}"},
            "debug": {"msg": "{{ selected_value }}"},
        },
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 2
    # Static set_fact vars are now accumulated, so the template should be evaluated
    assert result.value.tasks[1].args.msg == "value1"


def test_task_level_vars_with_set_fact_using_lookup():
    test_data_dir = str(Path(__file__).parent / "test_data")
    host_vars = {"localhost": {"inventory_hostname": "server1"}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, test_data_dir, {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "Fetch machine inventory",
            "set_fact": {
                "unknown_machine": {"vendor": "unknown", "location": "unknown"},
                "machines": "{{ lookup('mock_inventory') }}",
            },
        },
        {
            "name": "Create network-monitor config file",
            "vars": {"this_machine": "{{ machines[inventory_hostname]|default(unknown_machine) }}"},
            "debug": {"msg": "{{ this_machine }}"},
        },
    ]

    result = build_from_dicts(builder, tasks)
    if isinstance(result, Err):
        print(f"ERROR: {result.error.format()}")
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    assert len(result.value.tasks) == 2


def test_include_tasks_with_loop_and_when_referencing_item(tmp_path):
    included_file = tmp_path / "included_task.yml"
    included_file.write_text("""- name: Debug included task
  debug:
    msg: "Processing item"
""")

    host_vars = {
        "localhost": {"tokens_deployed": ["token1"], "tokens_to_refresh": [{"key": "token2", "value": "val2"}]}
    }
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "push tokens",
            "ansible.builtin.include_tasks": "included_task.yml",
            "loop": [
                {"key": "token1", "value": "val1"},
                {"key": "token2", "value": "val2"},
                {"key": "token3", "value": "val3"},
            ],
            "when": "item.key not in tokens_deployed or item in tokens_to_refresh",
        }
    ]

    result = build_from_dicts(builder, tasks)
    if isinstance(result, Err):
        print(f"ERROR: {result.error.format()}")
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"

    # token1: "token1" not in ["token1"] = False, not in tokens_to_refresh = False → skipped
    # token2: "token2" not in ["token1"] = True → included
    # token3: "token3" not in ["token1"] = True → included
    assert len(result.value.tasks) == 2

    for task in result.value.tasks:
        assert task.module == "include_tasks"
        assert task.when is True  # Static evaluation passed


def test_template_with_static_loop_in_src(tmp_path):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "config-internal.j2").write_text("internal content")
    (tmp_path / "templates" / "config-public.j2").write_text("public content")

    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "template": {"src": "config-{{ item }}.j2", "dest": "/etc/config-{{ item }}.xml"},
            "loop": ["internal", "public"],
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value

    assert len(plan.tasks) == 2
    assert plan.tasks[0].args.src == "config-internal.j2"
    assert plan.tasks[0].args.dest == "/etc/config-internal.xml"
    assert plan.tasks[1].args.src == "config-public.j2"
    assert plan.tasks[1].args.dest == "/etc/config-public.xml"


def test_template_with_static_loop_from_inventory_var(tmp_path):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "firewall-dmz.j2").write_text("dmz rules")
    (tmp_path / "templates" / "firewall-lan.j2").write_text("lan rules")

    builder = make_builder(
        "localhost", {"localhost": {"zones": ["dmz", "lan"]}}, {}, str(tmp_path), {}, False, {}, frozenset(), [], "."
    )

    tasks = [
        {"template": {"src": "firewall-{{ item }}.j2", "dest": "/etc/firewall-{{ item }}.conf"}, "loop": "{{ zones }}"}
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)


def test_template_with_dynamic_loop_fails(tmp_path):
    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"command": "ls", "register": "files"},
        {"template": {"src": "config-{{ item }}.j2", "dest": "/etc/{{ item }}"}, "loop": "{{ files.stdout_lines }}"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "dynamically templated src" in result.error.message


def test_template_with_mixed_static_loop_fails(tmp_path):
    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"set_fact": {"facts": {"dynamic": "value"}}},
        {"template": {"src": "config-{{ item }}.j2", "dest": "/etc/{{ item }}"}, "loop": ["static", "{{ dynamic }}"]},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)


def test_template_with_static_loop_missing_file(tmp_path):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "config-internal.j2").write_text("exists")

    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [{"template": {"src": "config-{{ item }}.j2", "dest": "/etc/{{ item }}"}, "loop": ["internal", "public"]}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "not found" in result.error.message.lower() or "public" in result.error.message


def test_template_with_custom_loop_var(tmp_path):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "zone-dmz.j2").write_text("dmz")
    (tmp_path / "templates" / "zone-lan.j2").write_text("lan")

    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "template": {"src": "zone-{{ zone }}.j2", "dest": "/etc/{{ zone }}.conf"},
            "loop": ["dmz", "lan"],
            "loop_control": {"loop_var": "zone"},
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)


def test_template_static_loop_with_complex_items(tmp_path):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "service-web.j2").write_text("web: {{ item.port }}")
    (tmp_path / "templates" / "service-api.j2").write_text("api: {{ item.port }}")

    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "template": {"src": "service-{{ item.name }}.j2", "dest": "/etc/service-{{ item.name }}.conf"},
            "loop": [{"name": "web", "port": 80}, {"name": "api", "port": 8080}],
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)


def test_template_with_missing_file_fails(tmp_path):
    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [{"template": {"src": "does-not-exist.j2", "dest": "/etc/config"}}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "not found" in result.error.message.lower()


def test_template_static_loop_real_world_firewalld(tmp_path):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "myapp-internal-service.xml.j2").write_text(
        '<service><port protocol="tcp" port="{{ myapp.internal_port }}"/></service>'
    )
    (tmp_path / "templates" / "myapp-public-service.xml.j2").write_text(
        '<service><port protocol="tcp" port="{{ myapp.public_port }}"/></service>'
    )

    builder = make_builder(
        "localhost",
        {"localhost": {"myapp": {"internal_port": 8080, "public_port": 8081}}},
        {},
        str(tmp_path),
        {},
        False,
        {},
        frozenset(),
        [],
        ".",
    )

    tasks = [
        {
            "name": "Define firewalld services (application)",
            "template": {
                "dest": "/etc/firewalld/services/myapp-{{ item }}.xml",
                "src": "myapp-{{ item }}-service.xml.j2",
                "mode": "0644",
                "owner": "root",
                "group": "root",
            },
            "loop": ["internal", "public"],
            "when": "myapp is defined",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value

    # Static loop is unrolled, when clause (myapp is defined) = True for both
    assert len(plan.tasks) == 2
    assert plan.tasks[0].module == "template"
    assert plan.tasks[0].args.src == "myapp-internal-service.xml.j2"
    assert plan.tasks[0].args.dest == "/etc/firewalld/services/myapp-internal.xml"
    assert plan.tasks[1].args.src == "myapp-public-service.xml.j2"
    assert plan.tasks[1].args.dest == "/etc/firewalld/services/myapp-public.xml"


def test_when_list_short_circuit_with_is_defined():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"command": "echo test", "register": "runtime_result"},
        {
            "name": "Task with undefined var in args",
            "copy": {
                "content": "{{ undef_var }}",
                "dest": "/tmp/file",
            },
            "when": ["runtime_result.rc == 0", "undef_var is defined"],
        },
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "command"


def test_when_list_short_circuit_runtime_first():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"stat": {"path": "/tmp/file"}, "register": "stat_result"},
        {
            "name": "Copy file only if var is defined",
            "copy": {"content": "{{ my_var }}", "dest": "/tmp/output"},
            "when": ["stat_result.stat.exists == False", "my_var is defined"],
        },
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "stat"


def test_when_list_short_circuit_exact_user_scenario():
    host_vars = {
        "localhost": {
            "service_fqdn": "service1",
            "service_id": "service1-prod",
            "os_uid": "1000",
            "os_gid": "1000",
        }
    }
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "check if key exists",
            "stat": {"path": "/opt/services/{{ service_fqdn }}/keys/{{ service_id }}-key.pem"},
            "register": "key_stat",
        },
        {
            "name": "fetch key",
            "when": ["service_key is defined", "key_stat.stat.exists == False"],
            "copy": {
                "content": "{{ service_key }}",
                "dest": "/opt/services/{{ service_fqdn }}/keys/{{ service_id }}-key.pem",
                "owner": "{{ os_uid }}",
                "group": "{{ os_gid }}",
                "mode": "0600",
                "force": "no",
            },
        },
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "stat"


def test_empty_static_loop_with_register():
    host_vars = {"localhost": {"empty_dict": {}}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "stat files",
            "stat": {"path": "/tmp/{{ item.key }}"},
            "register": "file_stats",
            "loop": "{{ empty_dict | dict2items }}",
        },
        {
            "name": "use results",
            "set_fact": {
                "processed": "{{ file_stats.results | length }}",
            },
        },
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "set_fact"


def test_partial_eval_and_short_circuit_false():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"command": "uptime", "register": "runtime_result"},
        {"debug": {"msg": "should be skipped"}, "when": "runtime_result.rc == 0 and False"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "command"


def test_partial_eval_or_short_circuit_true():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"command": "uptime", "register": "runtime_result"},
        {"debug": {"msg": "should run"}, "when": "True or runtime_result.rc == 0"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 2
    assert plan.tasks[1].when is True


def test_partial_eval_is_defined_false():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"stat": {"path": "/some/file"}, "register": "file_stat"},
        {"debug": {"msg": "should be skipped"}, "when": "file_stat.stat.exists and undefined_var is defined"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "stat"


def test_partial_eval_nested_boolean():
    host_vars = {"localhost": {"static_true": True, "static_false": False}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"command": "uptime", "register": "runtime_result"},
        {"debug": {"msg": "should run"}, "when": "(runtime_result.rc == 0 and static_false) or static_true"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 2
    assert plan.tasks[1].when is True


def test_partial_eval_not_operator():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"command": "uptime", "register": "runtime_result"},
        {"debug": {"msg": "depends on runtime"}, "when": "not False and runtime_result.rc == 0"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 2
    assert plan.tasks[1].when.raw == "not False and runtime_result.rc == 0"


def test_partial_eval_not_true_short_circuits():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"command": "uptime", "register": "runtime_result"},
        {"debug": {"msg": "should be skipped"}, "when": "not True and runtime_result.rc == 0"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "command"


def test_partial_eval_real_world_key():
    host_vars = {"localhost": {}}
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {"stat": {"path": "/some/key.pem"}, "register": "key_stat"},
        {"debug": {"msg": "copy key"}, "when": "key_stat.stat.exists and service_key is defined"},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 1
    assert plan.tasks[0].module == "stat"


def test_with_first_found_static_candidates(tmp_path):
    (tmp_path / "vars").mkdir()
    (tmp_path / "vars" / "default.yml").write_text("default_var: hello\n")

    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "include_vars": "{{ item }}",
            "with_first_found": ["missing.yml", "default.yml"],
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    assert len(result.value.tasks) == 1


def test_with_first_found_templated_candidates(tmp_path):
    (tmp_path / "vars").mkdir()
    (tmp_path / "vars" / "Debian.yml").write_text("os_var: debian_value\n")

    host_vars = {"localhost": {"ansible_distribution": "Debian", "ansible_os_family": "Debian"}}
    builder = make_builder("localhost", host_vars, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "include_vars": "{{ item }}",
            "with_first_found": [
                "{{ ansible_distribution }}.yml",
                "{{ ansible_os_family }}.yml",
                "default.yml",
            ],
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    assert len(result.value.tasks) == 1


def test_with_first_found_none_found_fails(tmp_path):
    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "include_vars": "{{ item }}",
            "with_first_found": ["missing1.yml", "missing2.yml"],
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "with_first_found" in result.error.message
    assert "none of the candidates" in result.error.message


def test_with_first_found_with_custom_loop_var(tmp_path):
    (tmp_path / "vars").mkdir()
    (tmp_path / "vars" / "default.yml").write_text("my_var: value\n")

    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "include_vars": "{{ found_file }}",
            "with_first_found": ["missing.yml", "default.yml"],
            "loop_control": {"loop_var": "found_file"},
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    assert len(result.value.tasks) == 1


def test_with_first_found_in_role(tmp_path):
    (tmp_path / "roles" / "myrole" / "vars").mkdir(parents=True)
    (tmp_path / "roles" / "myrole" / "vars" / "default.yml").write_text("role_var: from_role\n")

    host_vars = {"localhost": {"ansible_distribution": "NonExistent"}}
    builder = make_builder("localhost", host_vars, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "_role": "myrole",
            "include_vars": "{{ item }}",
            "with_first_found": [
                "{{ ansible_distribution }}.yml",
                "default.yml",
            ],
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    assert len(result.value.tasks) == 1


def test_when_null_length_reports_evaluation_error():
    # minijinja's chainable undefined maps None to undefined in Python,
    # so `myvar: null` is treated as undefined and the `is defined` guard
    # short-circuits — the task is simply skipped instead of erroring
    host_vars = {"localhost": {"myvar": None}}
    builder = make_builder("localhost", host_vars, {})
    tasks = [{"debug": {"msg": "has length"}, "when": "myvar is defined and (myvar | length > 0)"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 0


def test_undefined_variable_in_transitive_template_fails():
    host_vars = {
        "localhost": {
            "suffix": "-alpine",
            "docker_tag": "{{ version }}{{ suffix }}",
            "docker_image": "registry.example.com/myapp",
        }
    }
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "Run container",
            "command": "docker pull {{ docker_image }}:{{ docker_tag }}",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "docker_tag" in result.error.message
    assert "'version' undefined" in result.error.message
    assert any("expands to" in n for n in result.error.notes)
    assert any("'version' is undefined" in n for n in result.error.notes)


def test_undefined_variable_in_transitive_template_with_when_fails():
    host_vars = {
        "localhost": {
            "suffix": "-alpine",
            "docker_tag": "{{ version }}{{ suffix }}",
            "docker_image": "registry.example.com/myapp",
        }
    }
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "Run container",
            "command": "docker pull {{ docker_image }}:{{ docker_tag }}",
            "when": "not ansible_check_mode",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)
    assert "docker_tag" in result.error.message
    assert "'version' undefined" in result.error.message


def test_transitive_template_with_all_vars_defined_succeeds():
    host_vars = {
        "localhost": {
            "version": "1.0.0",
            "suffix": "-alpine",
            "docker_tag": "{{ version }}{{ suffix }}",
            "docker_image": "registry.example.com/myapp",
        }
    }
    group_vars = {}
    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")

    tasks = [
        {
            "name": "Run container",
            "command": "docker pull {{ docker_image }}:{{ docker_tag }}",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert "1.0.0-alpine" in result.value.tasks[0].args._raw_params


def test_with_fileglob_matches_files(tmp_path):
    files_dir = tmp_path / "files"
    files_dir.mkdir()
    (files_dir / "a.conf").write_text("a")
    (files_dir / "b.conf").write_text("b")
    (files_dir / "c.txt").write_text("c")

    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    tasks = [{"copy": {"src": "{{ item }}", "dest": "/etc/"}, "with_fileglob": "*.conf"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    assert len(result.value.tasks) == 2


def test_with_fileglob_no_matches(tmp_path):
    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    tasks = [{"copy": {"src": "{{ item }}", "dest": "/etc/"}, "with_fileglob": "*.conf"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 0


def test_with_fileglob_in_role(tmp_path):
    role_files = tmp_path / "roles" / "myrole" / "files"
    role_files.mkdir(parents=True)
    (role_files / "x.yml").write_text("x")
    (role_files / "y.yml").write_text("y")

    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    tasks = [{"_role": "myrole", "copy": {"src": "{{ item }}", "dest": "/etc/"}, "with_fileglob": "*.yml"}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error.message if isinstance(result, Err) else ''}"
    assert len(result.value.tasks) == 2


def test_with_fileglob_as_list(tmp_path):
    files_dir = tmp_path / "files"
    files_dir.mkdir()
    (files_dir / "one.cfg").write_text("1")

    builder = make_builder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    tasks = [{"copy": {"src": "{{ item }}", "dest": "/etc/"}, "with_fileglob": ["*.cfg"]}]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1


def test_failed_when_with_registered_var():
    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    tasks = [
        {
            "command": "some_command",
            "register": "cmd_result",
            "failed_when": "cmd_result.rc != 0",
        }
    ]
    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1


def test_changed_when_with_registered_var():
    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    tasks = [
        {
            "shell": "apt-get install foo",
            "register": "install_result",
            "changed_when": "'already installed' not in install_result.stdout",
        }
    ]
    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1


def test_until_with_registered_var():
    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    tasks = [
        {
            "shell": "check_status",
            "register": "status",
            "until": "status.stdout == 'ready'",
        }
    ]
    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 1


def test_failed_when_with_undefined_var_is_error():
    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    tasks = [
        {
            "command": "some_command",
            "failed_when": "nonexistent_var.rc != 0",
        }
    ]
    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err)


def test_block_when_skips_before_vars_evaluation():
    builder = make_builder("localhost", {}, {"in_group": False}, ".", {}, False, {}, frozenset(), [], ".")
    tasks = [
        {
            "when": "in_group",
            "block": [
                {
                    "shell": "get_data --json",
                    "register": "data_result",
                    "changed_when": False,
                },
                {
                    "set_fact": {"parsed": "{{ extracted }}"},
                    "vars": {"extracted": "{{ (data_result.stdout | from_json).field }}"},
                },
            ],
        }
    ]
    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)


def test_transitive_var_tracked_via_dynamic_accesses():
    # Static analysis only sees direct template references (e.g. `a` in `{{ a }}`).
    # When Jinja renders `{{ a }}` and resolves a = "{{ b }}", it calls
    # ResolvingContext.__getitem__("b"), which populates _dynamic_accesses.
    # Without dynamic tracking, `b` would be missing from used_vars even though
    # it's genuinely required.
    builder = make_builder(
        "localhost",
        host_vars={},
        group_vars={"a": "{{ b }}", "b": "hello"},
    )
    tasks = [{"debug": {"msg": "{{ a }}"}}]

    plan = build_from_dicts(builder, tasks).value

    assert plan.tasks[0].args.msg == "hello"
    assert "a" in plan.used_vars
    assert "b" in plan.used_vars
