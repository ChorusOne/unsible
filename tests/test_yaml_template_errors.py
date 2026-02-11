import tempfile
from pathlib import Path

import pytest

from unsible.errors import YamlParseError
from unsible.marked_yaml import load_yaml_all


def test_unquoted_template_simple():
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write(
            """---
- name: Test
  hosts: localhost
  tasks:
    - name: Test task
      debug:
        msg: test
      vars:
        k: {{asd}}
"""
        )
        f.flush()
        path = Path(f.name)

    try:
        with pytest.raises(YamlParseError) as exc_info:
            load_yaml_all(path)

        error_msg = str(exc_info.value)
        assert "Found unquoted Jinja2 template" in error_msg
        assert "k: {{asd}}" in error_msg
        assert 'k: "{{asd}}"' in error_msg
    finally:
        path.unlink()


def test_unquoted_template_with_suffix():
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write(
            """---
- name: Test
  hosts: localhost
  tasks:
    - name: Test task
      debug:
        msg: test
      vars:
        k: {{asd}}/22
"""
        )
        f.flush()
        path = Path(f.name)

    try:
        with pytest.raises(YamlParseError) as exc_info:
            load_yaml_all(path)

        error_msg = str(exc_info.value)
        assert "Found unquoted Jinja2 template" in error_msg
        assert "k: {{asd}}/22" in error_msg
        assert 'k: "{{asd}}/22"' in error_msg
    finally:
        path.unlink()
