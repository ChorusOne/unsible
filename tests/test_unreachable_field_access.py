from tests.helpers import build_from_dicts, make_builder
from unsible.errors import Err, Ok


def _builder(**extra_vars):
    return make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars=extra_vars,
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )


def test_and_guard_false_skips_field_validation():
    builder = _builder(enabled=False)

    tasks = [
        {
            "debug": {"msg": "{{ result.detail.value }}"},
            "vars": {"result": {"skipped": True, "changed": False}},
            "when": "enabled and result.detail.value",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Guard is False, right side should be unreachable: {result}"


def test_and_guard_true_validates_field():
    builder = _builder(enabled=True)

    tasks = [
        {
            "debug": {"msg": "test"},
            "vars": {"result": {"skipped": True, "changed": False}},
            "when": "enabled and result.detail.value",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err), "Guard is True, result.detail.value should be validated and fail"


def test_or_guard_true_skips_field_validation():
    builder = _builder(skip=True)

    tasks = [
        {
            "debug": {"msg": "test"},
            "vars": {"result": {"skipped": True, "changed": False}},
            "when": "skip or result.detail.value",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Guard is True, right side of or should be unreachable: {result}"


def test_or_guard_false_validates_field():
    builder = _builder(skip=False)

    tasks = [
        {
            "debug": {"msg": "test"},
            "vars": {"result": {"skipped": True, "changed": False}},
            "when": "skip or result.detail.value",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err), "Guard is False, result.detail.value should be validated and fail"


def test_not_skipped_and_field_access_pattern():
    builder = _builder(feature_enabled=False)

    tasks = [
        {
            "debug": {"msg": "test"},
            "vars": {"check_result": {"skipped": True, "changed": False}},
            "when": "feature_enabled and not check_result.skipped and check_result.detail.status",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"feature_enabled is False, entire right side should be unreachable: {result}"


def test_same_var_in_both_branches_only_unreachable_skipped():
    builder = _builder(enabled=False)

    tasks = [
        {
            "debug": {"msg": "{{ result.changed }}"},
            "vars": {"result": {"skipped": True, "changed": False}},
            "when": "enabled and result.detail.value",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"result.changed is valid and result.detail.value is unreachable: {result}"


def test_nested_and_chain_short_circuits():
    builder = _builder(first=False, second=True)

    tasks = [
        {
            "debug": {"msg": "test"},
            "vars": {"data": {"skipped": True, "changed": False}},
            "when": "first and second and data.detail.value",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"first is False, everything after should be unreachable: {result}"


def test_field_access_in_template_value_with_when_guard():
    builder = _builder(feature_enabled=False)

    tasks = [
        {
            "debug": {"msg": "Status: {{ check_result.detail.status }}"},
            "vars": {"check_result": {"skipped": True, "changed": False}},
            "when": "feature_enabled",
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"when is False so the task is skipped, template not evaluated: {result}"


def test_condexpr_false_branch_unreachable():
    builder = _builder(enabled=False)

    tasks = [
        {
            "debug": {"msg": "{{ data.detail.value if enabled else 'default' }}"},
            "vars": {"data": {"skipped": True, "changed": False}},
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"enabled is False, expr1 of CondExpr should be unreachable: {result}"


def test_condexpr_true_branch_unreachable():
    builder = _builder(enabled=True)

    tasks = [
        {
            "debug": {"msg": "{{ 'active' if enabled else data.detail.value }}"},
            "vars": {"data": {"skipped": True, "changed": False}},
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"enabled is True, expr2 of CondExpr should be unreachable: {result}"


def test_no_guard_still_validates():
    builder = _builder()

    tasks = [
        {
            "debug": {"msg": "{{ data.nonexistent }}"},
            "vars": {"data": {"existing": 1}},
        }
    ]

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err), "No guard, invalid field access should be caught"
