from tests.helpers import build_from_dicts, make_builder
from unsible.errors import Err, Ok


def test_var_referencing_undefined_var_errors():
    host_vars = {
        "host1": {
            "var": "{{ def_in_file_1 }}",
        },
    }

    builder = make_builder("host1", host_vars)
    tasks = [
        {"debug": {"msg": "{{ var }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err), f"Expected Err for undefined transitive var, got {result}"
    assert "def_in_file_1" in str(result.error)


def test_dict_with_unresolvable_nested_template_errors():
    host_vars = {
        "host1": {
            "config_overrides": {
                "good_key": "static_value",
                "bad_key": "{{ undefined_var }}",
            },
        },
    }

    builder = make_builder("host1", host_vars)
    tasks = [
        {"debug": {"msg": "{{ config_overrides }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err), f"Expected Err for dict with unresolvable template value, got {result}"
    assert "undefined_var" in str(result.error)


def test_dict_is_undefined_when_nested_var_unresolvable():
    host_vars = {
        "host1": {
            "config_overrides": {
                "good_key": "static_value",
                "bad_key": "{{ undefined_var }}",
            },
        },
    }

    builder = make_builder("host1", host_vars)
    tasks = [
        {
            "debug": {"msg": "would use config_overrides"},
            "when": "config_overrides is defined",
        },
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok)
    assert len(result.value.tasks) == 0, "Task should be skipped because config_overrides is effectively undefined"


def test_dict_field_access_ok_despite_other_unresolved_field():
    host_vars = {
        "host1": {
            "config_overrides": {
                "good_key": "static_value",
                "bad_key": "{{ undefined_var }}",
            },
        },
    }

    builder = make_builder("host1", host_vars)
    tasks = [
        {"debug": {"msg": "{{ config_overrides.good_key }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Expected Ok when accessing a resolvable field, got {result}"


def test_dict_field_access_errors_on_unresolved_field():
    host_vars = {
        "host1": {
            "config_overrides": {
                "good_key": "static_value",
                "bad_key": "{{ undefined_var }}",
            },
        },
    }

    builder = make_builder("host1", host_vars)
    tasks = [
        {"debug": {"msg": "{{ config_overrides.bad_key }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err), f"Expected Err when accessing an unresolvable field, got {result}"
    assert "undefined_var" in str(result.error)


def test_dict_with_all_resolvable_templates_ok():
    host_vars = {
        "host1": {
            "my_value": "hello",
            "config": {
                "key": "{{ my_value }}",
            },
        },
    }

    builder = make_builder("host1", host_vars)
    tasks = [
        {"debug": {"msg": "{{ config }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Expected Ok for dict with resolvable templates, got {result}"


def test_dict_with_runtime_template_ok():
    builder = make_builder("host1")
    tasks = [
        {"command": "echo hello", "register": "cmd_result"},
        {
            "debug": {"msg": "{{ config }}"},
            "vars": {"config": {"key": "{{ cmd_result.stdout }}"}},
        },
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Expected Ok for dict with runtime template, got {result}"


def test_subscript_access_ok_despite_sibling_unresolvable_field():
    """servers['web1']['ip'] should not fail just because servers.web1
    also contains an unresolvable field. Double-subscript access generates
    two Getitem nodes; the prefix chain servers['web1'] must not cause
    find_missing_in_nested to scan the entire intermediate dict."""
    host_vars = {
        "host1": {
            "servers": {
                "web1": {
                    "ip": "10.0.0.1",
                    "config": "{{ chain }}",
                },
            },
        },
    }

    builder = make_builder("host1", host_vars)
    tasks = [
        {"debug": {"msg": "{{ servers['web1']['ip'] }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Expected Ok when accessing a resolvable subscript field, got {result}"
    assert result.value.tasks[0].args.msg == "10.0.0.1"


def test_subscript_then_dot_access_ok_despite_sibling_unresolvable_field():
    host_vars = {
        "host1": {
            "servers": {
                "web1": {
                    "ip": "10.0.0.1",
                    "config": "{{ chain }}",
                },
            },
        },
    }

    builder = make_builder("host1", host_vars)
    tasks = [
        {"debug": {"msg": "{{ servers['web1'].ip }}"}},
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Expected Ok when accessing a resolvable subscript+dot field, got {result}"
    assert result.value.tasks[0].args.msg == "10.0.0.1"
