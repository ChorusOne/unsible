import pytest

from unsible.marked_yaml import MarkedStr
from unsible.task_types import parse_args, parse_module_string_args

ms = lambda s: MarkedStr(s, None, None)


def test_parse_template_string_args():
    result = parse_module_string_args(
        "template", ms("src=appconfig.j2 dest=/etc/default/appconfig owner=root group=root mode=0644")
    )
    assert result == {
        "src": "appconfig.j2",
        "dest": "/etc/default/appconfig",
        "owner": "root",
        "group": "root",
        "mode": "0644",
    }


def test_parse_copy_string_args_with_quotes():
    result = parse_module_string_args("copy", ms('dest=/tmp/test.txt content="Hello World" mode=0644'))
    assert result == {"dest": "/tmp/test.txt", "content": "Hello World", "mode": "0644"}


def test_parse_file_string_args():
    result = parse_module_string_args("file", ms("path=/tmp/testdir state=directory mode=0755"))
    assert result == {"path": "/tmp/testdir", "state": "directory", "mode": "0755"}


def test_parse_command_string_args():
    result = parse_module_string_args("command", ms("ls -la /tmp"))
    assert result == {"_raw_params": "ls -la /tmp"}


def test_parse_shell_string_args():
    result = parse_module_string_args("shell", ms("echo $HOME"))
    assert result == {"_raw_params": "echo $HOME"}


def test_parse_script_string_args():
    result = parse_module_string_args("script", ms("/path/to/script.sh"))
    assert result == {"src": "/path/to/script.sh"}


def test_parse_include_tasks_string_args():
    result = parse_module_string_args("include_tasks", ms("tasks/common.yml"))
    assert result == {"file": "tasks/common.yml"}


def test_parse_get_url_string_args():
    result = parse_module_string_args(
        "get_url", ms("url=https://example.com/file.tar.gz dest=/tmp/file.tar.gz mode=0755")
    )
    assert result == {"url": "https://example.com/file.tar.gz", "dest": "/tmp/file.tar.gz", "mode": "0755"}


def test_parse_args_template_string():
    args = parse_args("template", ms("src=test.j2 dest=/tmp/test.txt owner=root mode=0644"))
    assert args.src == "test.j2"
    assert args.dest == "/tmp/test.txt"
    assert args.owner == "root"
    assert args.mode == "0644"


def test_parse_args_command_string():
    args = parse_args("command", ms("echo hello"))
    assert args._raw_params == "echo hello"


def test_invalid_key_value_pair_raises_error():
    with pytest.raises(ValueError, match="Invalid key=value pair"):
        parse_module_string_args("template", ms("src=test.j2 invalid_arg"))


def test_parse_args_with_jinja_templates():
    result = parse_module_string_args(
        "get_url",
        ms(
            "dest=/usr/local/bin/{{ app_bin }}-{{ app_version }} url=https://example.com/dist/{{ app_repo }}/{{ app_version }}/app mode=755"
        ),
    )
    assert result["dest"] == "/usr/local/bin/{{ app_bin }}-{{ app_version }}"
    assert result["url"] == "https://example.com/dist/{{ app_repo }}/{{ app_version }}/app"
    assert result["mode"] == "755"


def test_parse_args_with_jinja_in_quotes():
    result = parse_module_string_args("copy", ms('content="Hello {{ name }}" dest=/tmp/test.txt'))
    assert result["content"] == "Hello {{ name }}"
    assert result["dest"] == "/tmp/test.txt"
