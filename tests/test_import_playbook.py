import pytest

from unsible.play import parse_playbook


def _write(tmp_path, name, content):
    p = tmp_path / name
    p.write_text(content)
    return str(p)


def test_basic_import(tmp_path):
    _write(
        tmp_path,
        "child.yml",
        """\
- hosts: all
  name: child play
  tasks:
    - debug:
        msg: from child
""",
    )
    main = _write(
        tmp_path,
        "main.yml",
        """\
- import_playbook: child.yml
""",
    )
    plays = parse_playbook(main)
    assert len(plays) == 1
    assert plays[0].name == "child play"
    assert plays[0].hosts == ["all"]


def test_import_spliced_in_order(tmp_path):
    _write(
        tmp_path,
        "child.yml",
        """\
- hosts: child_hosts
  name: child
  tasks:
    - debug: msg=hi
""",
    )
    main = _write(
        tmp_path,
        "main.yml",
        """\
- hosts: first
  name: first play
  tasks: []
- import_playbook: child.yml
- hosts: last
  name: last play
  tasks: []
""",
    )
    plays = parse_playbook(main)
    assert [p.name for p in plays] == ["first play", "child", "last play"]


def test_import_with_vars(tmp_path):
    _write(
        tmp_path,
        "child.yml",
        """\
- hosts: all
  name: child
  vars:
    existing: original
  tasks: []
""",
    )
    main = _write(
        tmp_path,
        "main.yml",
        """\
- import_playbook: child.yml
  vars:
    injected: value
""",
    )
    plays = parse_playbook(main)
    assert len(plays) == 1
    assert plays[0].vars["injected"] == "value"
    assert plays[0].vars["existing"] == "original"


def test_import_vars_override_child_vars(tmp_path):
    _write(
        tmp_path,
        "child.yml",
        """\
- hosts: all
  name: child
  vars:
    myvar: child_value
  tasks: []
""",
    )
    main = _write(
        tmp_path,
        "main.yml",
        """\
- import_playbook: child.yml
  vars:
    myvar: parent_value
""",
    )
    plays = parse_playbook(main)
    assert plays[0].vars["myvar"] == "parent_value"


def test_import_fqcn(tmp_path):
    _write(
        tmp_path,
        "child.yml",
        """\
- hosts: all
  name: fqcn child
  tasks: []
""",
    )
    main = _write(
        tmp_path,
        "main.yml",
        """\
- ansible.builtin.import_playbook: child.yml
""",
    )
    plays = parse_playbook(main)
    assert len(plays) == 1
    assert plays[0].name == "fqcn child"


def test_import_multiple_plays_from_child(tmp_path):
    _write(
        tmp_path,
        "child.yml",
        """\
- hosts: group_a
  name: play A
  tasks: []
- hosts: group_b
  name: play B
  tasks: []
""",
    )
    main = _write(
        tmp_path,
        "main.yml",
        """\
- import_playbook: child.yml
""",
    )
    plays = parse_playbook(main)
    assert len(plays) == 2
    assert plays[0].name == "play A"
    assert plays[1].name == "play B"


def test_nested_import(tmp_path):
    _write(
        tmp_path,
        "grandchild.yml",
        """\
- hosts: all
  name: grandchild
  tasks: []
""",
    )
    _write(
        tmp_path,
        "child.yml",
        """\
- import_playbook: grandchild.yml
""",
    )
    main = _write(
        tmp_path,
        "main.yml",
        """\
- import_playbook: child.yml
""",
    )
    plays = parse_playbook(main)
    assert len(plays) == 1
    assert plays[0].name == "grandchild"


def test_circular_import_detected(tmp_path):
    _write(
        tmp_path,
        "a.yml",
        """\
- import_playbook: b.yml
""",
    )
    _write(
        tmp_path,
        "b.yml",
        """\
- import_playbook: a.yml
""",
    )
    with pytest.raises(ValueError, match="Circular import_playbook"):
        parse_playbook(str(tmp_path / "a.yml"))


def test_self_import_detected(tmp_path):
    _write(
        tmp_path,
        "self.yml",
        """\
- import_playbook: self.yml
""",
    )
    with pytest.raises(ValueError, match="Circular import_playbook"):
        parse_playbook(str(tmp_path / "self.yml"))


def test_import_missing_file(tmp_path):
    main = _write(
        tmp_path,
        "main.yml",
        """\
- import_playbook: nonexistent.yml
""",
    )
    with pytest.raises(FileNotFoundError, match="nonexistent.yml"):
        parse_playbook(main)


def test_import_from_subdirectory(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "child.yml").write_text("""\
- hosts: all
  name: subdir child
  tasks: []
""")
    main = _write(
        tmp_path,
        "main.yml",
        """\
- import_playbook: sub/child.yml
""",
    )
    plays = parse_playbook(main)
    assert len(plays) == 1
    assert plays[0].name == "subdir child"


def test_import_context_set(tmp_path):
    _write(
        tmp_path,
        "child.yml",
        """\
- hosts: all
  name: child
  tasks: []
""",
    )
    main = _write(
        tmp_path,
        "main.yml",
        """\
- name: Deploy Child
  import_playbook: child.yml
""",
    )
    plays = parse_playbook(main)
    assert len(plays) == 1
    assert len(plays[0].import_context) == 1
    entry = plays[0].import_context[0]
    assert entry.source_file == str(tmp_path / "main.yml")
    assert entry.name == "Deploy Child"
    assert entry.line == 0


def test_import_context_empty_for_direct_plays(tmp_path):
    main = _write(
        tmp_path,
        "main.yml",
        """\
- hosts: all
  name: direct
  tasks: []
""",
    )
    plays = parse_playbook(main)
    assert plays[0].import_context == ()


def test_import_context_nested_chain(tmp_path):
    _write(
        tmp_path,
        "grandchild.yml",
        """\
- hosts: all
  name: grandchild
  tasks: []
""",
    )
    _write(
        tmp_path,
        "child.yml",
        """\
- name: Import Grandchild
  import_playbook: grandchild.yml
""",
    )
    main = _write(
        tmp_path,
        "main.yml",
        """\
- name: Import Child
  import_playbook: child.yml
""",
    )
    plays = parse_playbook(main)
    assert len(plays) == 1
    ctx = plays[0].import_context
    assert len(ctx) == 2
    assert ctx[0].name == "Import Child"
    assert ctx[0].source_file == str(tmp_path / "main.yml")
    assert ctx[1].name == "Import Grandchild"
    assert ctx[1].source_file == str(tmp_path / "child.yml")
