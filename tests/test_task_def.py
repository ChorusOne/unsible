import pytest

from tests.helpers import _mark_recursive
from unsible.task_def import RawTask, parse_handler_def, parse_task_def


def _parse(raw: dict):
    raw = _mark_recursive(raw)
    return parse_task_def(RawTask(raw, "(test)"))


def test_multiple_modules_in_task_raises():
    with pytest.raises(ValueError, match="Task has multiple modules"):
        _parse({"debug": {"msg": "hi"}, "shell": "echo hello"})


def test_no_module_in_task_raises():
    with pytest.raises(ValueError, match="Could not determine module type"):
        _parse({"name": "just a name"})


@pytest.mark.parametrize(
    ("keyword", "value"),
    [
        ("any_errors_fatal", True),
        ("become_exe", "/usr/bin/sudo"),
        ("become_flags", "-H"),
        ("become_method", "sudo"),
        ("collections", ["ansible.builtin"]),
        ("connection", "local"),
        ("debugger", "on_failed"),
        ("delegate_facts", True),
        ("ignore_unreachable", True),
        ("module_defaults", {"ansible.builtin.command": {"chdir": "/tmp"}}),
        ("port", 2222),
        ("remote_user", "deploy"),
        ("throttle", 1),
        ("timeout", 30),
    ],
)
@pytest.mark.parametrize("parser", [parse_task_def, parse_handler_def])
@pytest.mark.parametrize("module_key", ["debug", "ansible.builtin.debug"])
def test_task_directives_do_not_count_as_modules(keyword, value, parser, module_key):
    raw = _mark_recursive({"name": "example", keyword: value, module_key: {"msg": "hello"}})

    task = parser(RawTask(raw, "(test)"))

    assert task.module == "debug"
    assert task.module_key == module_key


def test_unknown_keys_still_count_as_modules():
    with pytest.raises(ValueError, match="Task has multiple modules: debug, tiemout"):
        _parse({"debug": {"msg": "hi"}, "tiemout": 30})
