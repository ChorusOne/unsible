import pytest

from tests.helpers import _mark_recursive
from unsible.task_def import RawTask, parse_task_def


def _parse(raw: dict):
    raw = _mark_recursive(raw)
    return parse_task_def(RawTask(raw, "(test)"))


def test_multiple_modules_in_task_raises():
    with pytest.raises(ValueError, match="Task has multiple modules"):
        _parse({"debug": {"msg": "hi"}, "shell": "echo hello"})


def test_no_module_in_task_raises():
    with pytest.raises(ValueError, match="Could not determine module type"):
        _parse({"name": "just a name"})
