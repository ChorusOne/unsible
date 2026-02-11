import pytest

from tests.helpers import build_from_dicts, make_builder
from unsible.errors import Err, Ok, format_basic
from unsible.modules import DebugArgs
from unsible.task_types import BlockArgs, BlockTask


def test_simple_block():
    tasks = [{"block": [{"debug": {"msg": "Task 1"}}, {"debug": {"msg": "Task 2"}}]}]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    block_task = plan.tasks[0]
    assert block_task.module == "block"
    assert block_task.module == "block"
    assert isinstance(block_task.args, BlockArgs)
    assert len(block_task.args.tasks) == 2

    # Verify tasks are typed BlockTask objects
    task1 = block_task.args.tasks[0]
    assert isinstance(task1, BlockTask)
    assert task1.module == "debug"
    assert isinstance(task1.args, DebugArgs)
    assert task1.args.msg == "Task 1"

    task2 = block_task.args.tasks[1]
    assert isinstance(task2, BlockTask)
    assert task2.module == "debug"
    assert isinstance(task2.args, DebugArgs)
    assert task2.args.msg == "Task 2"


def test_block_with_when():
    tasks = [
        {"block": [{"debug": {"msg": "Task 1"}}, {"debug": {"msg": "Task 2"}}], "when": 'ansible_os_family == "Debian"'}
    ]

    host_vars = {"localhost": {"ansible_os_family": "Ubuntu"}}
    builder = make_builder("localhost", host_vars, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 0


def test_block_with_static_when():
    tasks = [{"block": [{"debug": {"msg": "Task 1"}}], "when": "deploy_enabled"}]

    host_vars = {"localhost": {"deploy_enabled": True}}
    builder = make_builder("localhost", host_vars, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    block_task = plan.tasks[0]
    assert block_task.module == "block"
    assert isinstance(block_task.args, BlockArgs)
    assert block_task.when is True


def test_block_tasks_with_individual_when():
    tasks = [{"block": [{"debug": {"msg": "Task 1"}, "when": "check_something"}, {"debug": {"msg": "Task 2"}}]}]

    host_vars = {"localhost": {"check_something": True}}
    builder = make_builder("localhost", host_vars, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    block_task = plan.tasks[0]
    assert block_task.module == "block"
    assert isinstance(block_task.args, BlockArgs)

    task1 = block_task.args.tasks[0]
    assert isinstance(task1, BlockTask)
    assert task1.when is True  # Static variable check_something evaluates to True

    task2 = block_task.args.tasks[1]
    assert isinstance(task2, BlockTask)
    assert task2.when is True


def test_nested_blocks():
    tasks = [
        {
            "block": [
                {"debug": {"msg": "Outer 1"}},
                {"block": [{"debug": {"msg": "Inner 1"}}, {"debug": {"msg": "Inner 2"}}]},
                {"debug": {"msg": "Outer 2"}},
            ]
        }
    ]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    outer_block = plan.tasks[0]
    assert outer_block.module == "block"
    assert isinstance(outer_block.args, BlockArgs)
    assert len(outer_block.args.tasks) == 3

    # First task is debug
    task1 = outer_block.args.tasks[0]
    assert isinstance(task1, BlockTask)
    assert task1.module == "debug"
    assert isinstance(task1.args, DebugArgs)
    assert task1.args.msg == "Outer 1"

    # Middle task is a nested block
    middle = outer_block.args.tasks[1]
    assert isinstance(middle, BlockTask)
    assert middle.module == "block"
    assert isinstance(middle.args, BlockArgs)
    assert len(middle.args.tasks) == 2

    inner1 = middle.args.tasks[0]
    assert isinstance(inner1, BlockTask)
    assert isinstance(inner1.args, DebugArgs)
    assert inner1.args.msg == "Inner 1"

    inner2 = middle.args.tasks[1]
    assert isinstance(inner2, BlockTask)
    assert isinstance(inner2.args, DebugArgs)
    assert inner2.args.msg == "Inner 2"

    # Last task is debug
    task3 = outer_block.args.tasks[2]
    assert isinstance(task3, BlockTask)
    assert task3.module == "debug"
    assert isinstance(task3.args, DebugArgs)
    assert task3.args.msg == "Outer 2"


def test_block_with_loop():

    tasks = [{"block": [{"debug": {"msg": "Item: {{ item }}"}}], "loop": [1, 2, 3]}]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    with pytest.raises(ValueError, match="'loop' is not a valid attribute for a Block"):
        build_from_dicts(builder, tasks)


def test_block_with_with_items():

    tasks = [{"block": [{"debug": {"msg": "Item: {{ item }}"}}], "with_items": [1, 2, 3]}]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    with pytest.raises(ValueError, match="'with_items' is not a valid attribute for a Block"):
        build_from_dicts(builder, tasks)


def test_block_template_resolution():
    tasks = [{"block": [{"debug": {"msg": "Port: {{ http_port }}"}}, {"debug": {"msg": "Env: {{ env }}"}}]}]

    host_vars = {"localhost": {"http_port": 8080}}
    group_vars = {"env": "production"}

    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    block_task = plan.tasks[0]
    assert block_task.module == "block"
    assert isinstance(block_task.args, BlockArgs)

    task1 = block_task.args.tasks[0]
    assert isinstance(task1, BlockTask)
    assert isinstance(task1.args, DebugArgs)
    assert task1.args.msg == "Port: 8080"

    task2 = block_task.args.tasks[1]
    assert isinstance(task2, BlockTask)
    assert isinstance(task2.args, DebugArgs)
    assert task2.args.msg == "Env: production"


def test_block_with_vars():
    tasks = [
        {
            "block": [{"debug": {"msg": "Value: {{ block_var }}"}}, {"debug": {"msg": "Combined: {{ combined_var }}"}}],
            "vars": {"block_var": "hello", "combined_var": "{{ block_var }}_world"},
        }
    ]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    block_task = plan.tasks[0]
    assert block_task.module == "block"
    assert len(block_task.args.tasks) == 2

    task1 = block_task.args.tasks[0]
    assert isinstance(task1.args, DebugArgs)
    assert task1.args.msg == "Value: hello"

    task2 = block_task.args.tasks[1]
    assert isinstance(task2.args, DebugArgs)
    assert task2.args.msg == "Combined: hello_world"


def test_block_vars_can_reference_host_vars():
    host_vars = {"localhost": {"base_var": "from_host"}}
    group_vars = {"group_var": "from_group"}

    tasks = [
        {"block": [{"debug": {"msg": "{{ block_var }}"}}], "vars": {"block_var": "{{ base_var }}_{{ group_var }}"}}
    ]

    builder = make_builder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")
    plan = build_from_dicts(builder, tasks).value

    block_task = plan.tasks[0]
    task = block_task.args.tasks[0]
    assert isinstance(task.args, DebugArgs)
    assert task.args.msg == "from_host_from_group"


def test_block_vars_scope_limited_to_block():
    tasks = [
        {"block": [{"debug": {"msg": "{{ block_var }}"}}], "vars": {"block_var": "hello"}},
        {"debug": {"msg": "{{ block_var }}"}},
    ]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err)
    assert "Undefined variables" in format_basic(result.error, "localhost")
    assert "block_var" in format_basic(result.error, "localhost")


def test_block_when_undefined_var_skips_validation():
    tasks = [
        {
            "name": "Block with undefined var check",
            "when": "config_keys is defined and (config_keys | length) > 0",
            "block": [{"set_fact": {"result": "{{ config_keys | list }}"}}],
        }
    ]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 0


def test_nested_block_when_undefined_var_skips_validation():
    tasks = [
        {
            "name": "Outer block",
            "block": [
                {"debug": {"msg": "Before inner block"}},
                {
                    "name": "Inner block with undefined var check",
                    "when": "config_keys is defined and (config_keys | length) > 0",
                    "block": [
                        {"set_fact": {"configured_keys": "{{ config_tokens | list }}"}},
                        {"set_fact": {"matched_keys": "{{ config_keys | list }}"}},
                    ],
                },
                {"debug": {"msg": "After inner block"}},
            ],
        }
    ]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 1

    outer_block = plan.tasks[0]
    assert outer_block.module == "block"
    assert len(outer_block.args.tasks) == 2

    first_task = outer_block.args.tasks[0]
    assert first_task.module == "debug"
    assert first_task.args.msg == "Before inner block"

    second_task = outer_block.args.tasks[1]
    assert second_task.module == "debug"
    assert second_task.args.msg == "After inner block"


def test_block_when_with_child_loop():
    tasks = [
        {
            "when": "item.type == 'type1'",
            "block": [
                {
                    "debug": {"msg": "Processing {{ item.name }}"},
                    "loop": [{"type": "type1", "name": "A"}, {"type": "type2", "name": "B"}],
                }
            ],
        }
    ]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value

    assert len(plan.tasks) == 1
    block_task = plan.tasks[0]
    assert block_task.module == "block"
    assert isinstance(block_task.args, BlockArgs)
    assert len(block_task.args.tasks) == 1

    debug_task = block_task.args.tasks[0]
    assert debug_task.module == "debug"
    assert isinstance(debug_task.args, DebugArgs)
    assert debug_task.args.msg == "Processing A"
    assert debug_task.when is True


def test_block_when_false_skips_child_template_evaluation():
    tasks = [
        {
            "set_fact": {"should_run": False},
        },
        {
            "when": "should_run",
            "block": [
                {
                    "set_fact": {
                        "value": "{{ undefined_var_that_will_explode }}",
                    }
                }
            ],
        },
    ]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 1


def test_vars_with_unevaluatable_template_are_kept_as_runtime():
    tasks = [
        {
            "set_fact": {"command_result": {"skipped": True}},
        },
        {
            "set_fact": {"value": "{{ processed }}"},
            "vars": {"processed": "{{ (command_result.stdout | from_json).field }}"},
        },
    ]

    builder = make_builder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 2

    task = plan.tasks[1]
    assert task.module == "set_fact"
