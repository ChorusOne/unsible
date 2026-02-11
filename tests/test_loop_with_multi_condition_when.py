from tests.helpers import build_from_dicts, make_builder
from unsible.errors import Ok


def test_loop_skipped_when_non_loop_condition_is_false():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "name": "Register task that is skipped",
            "debug": {"msg": "should not run"},
            "register": "skipped_result",
            "when": False,
        },
        {
            "name": "Loop over skipped result",
            "debug": {"msg": "{{ item }}"},
            "loop": "{{ skipped_result.results }}",
            "when": [
                False,
                "item != 'something'",
            ],
        },
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should skip the loop task without validating loop expression"
    plan = result.value
    assert len(plan.tasks) == 0


def test_loop_skipped_when_purge_flag_is_false():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={"purge_other_files": False},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "name": "List files",
            "debug": {"msg": "listing"},
            "register": "file_contents",
            "when": "purge_other_files | bool",
        },
        {
            "name": "Remove files",
            "debug": {"msg": "{{ item }}"},
            "loop": "{{ file_contents.files }}",
            "when": [
                "purge_other_files | bool",
                "item != 'keep_this'",
            ],
        },
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should skip loop task when first when condition is False"
    plan = result.value
    assert len(plan.tasks) == 0


def test_loop_evaluates_when_all_conditions_reference_loop_var():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "name": "Loop with item-dependent when",
            "debug": {"msg": "{{ item }}"},
            "loop": ["a", "b", "c"],
            "when": [
                "item != 'b'",
                "item != 'd'",
            ],
        },
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should process loop when all conditions reference loop var"
    plan = result.value
    assert len(plan.tasks) == 2
    assert plan.tasks[0].args.msg == "a"
    assert plan.tasks[1].args.msg == "c"


def test_loop_with_single_false_condition():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "name": "Loop that should be skipped",
            "debug": {"msg": "{{ item }}"},
            "loop": ["a", "b", "c"],
            "when": False,
        },
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should skip loop when single when is False"
    plan = result.value
    assert len(plan.tasks) == 0


def test_loop_with_static_false_condition_in_list():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={"enabled": False},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "name": "Loop with mixed conditions",
            "debug": {"msg": "{{ item }}"},
            "loop": ["a", "b", "c"],
            "when": [
                "enabled | bool",
                "item != 'b'",
                True,
            ],
        },
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should skip loop when static condition is False"
    plan = result.value
    assert len(plan.tasks) == 0
