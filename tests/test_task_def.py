import pytest

from tests.helpers import _mark_recursive
from unsible.marked_yaml import MarkedStr
from unsible.task_def import parse_task_def


def _parse(raw: dict):
    raw = _mark_recursive(raw)
    # huh, needed?
    raw.setdefault(MarkedStr("_source_file", None, None), "(test)")
    return parse_task_def(raw)


def test_multiple_modules_in_task_raises():
    with pytest.raises(ValueError, match="Task has multiple modules"):
        _parse({"debug": {"msg": "hi"}, "shell": "echo hello"})


def test_no_module_in_task_raises():
    with pytest.raises(ValueError, match="Could not determine module type"):
        _parse({"name": "just a name"})
