"""Test that tasks with when=False don't validate undefined variables in their arguments."""

from tests.helpers import build_from_dicts
from unsible.errors import Err, Ok
from unsible.plan_builder import PlanBuilder


def test_when_false_skips_undefined_var_validation(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {
        "host1": {},
    }

    group_vars = {}

    groups = {
        "group1": ["host2"],
        "group0": ["host1"],
    }

    tasks = [
        {
            "name": "Task only for group1",
            "when": "inventory_hostname in (groups['group1'])",
            "file": {
                "src": "/path/to/{{ undefined_var }}/file",
                "dest": "/tmp/output",
                "state": "link",
            },
        },
    ]

    # host1 is NOT in group1 (host2 is), so when evaluates to False
    builder = PlanBuilder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    # Task with when=False is not emitted
    assert len(plan.tasks) == 0


def test_when_true_validates_undefined_vars(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {
        "host1": {},
    }

    group_vars = {}

    groups = {
        "group1": ["host1"],
        "group0": ["host2"],
    }

    tasks = [
        {
            "name": "Task only for group1",
            "when": "inventory_hostname in (groups['group1'])",
            "file": {
                "src": "/path/to/{{ undefined_var }}/file",
                "dest": "/tmp/output",
                "state": "link",
            },
        },
    ]

    builder = PlanBuilder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err)
    assert "undefined_var" in str(result.error)
    assert "Undefined variables" in str(result.error)


def test_when_runtime_validates_all_vars(tmp_path):
    playbook_dir = str(tmp_path)

    host_vars = {
        "host1": {},
    }

    group_vars = {}

    groups = {
        "group1": ["host1"],
        "group0": ["host2"],
    }

    tasks = [
        {
            "name": "Check something",
            "command": "test",
            "register": "result",
        },
        {
            "name": "Task with runtime when",
            "when": "result.rc == 0",
            "file": {
                "src": "/path/to/{{ undefined_var }}/file",
                "dest": "/tmp/output",
                "state": "link",
            },
        },
    ]

    builder = PlanBuilder(
        "host1",
        host_vars,
        group_vars,
        playbook_dir,
        groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err)
    assert "undefined_var" in str(result.error)
    assert "Undefined variables" in str(result.error)
