from __future__ import annotations

from pathlib import Path

from unsible.lints.no_vars_access import check
from unsible.marked_yaml import load_yaml_file
from unsible.task_def import parse_tasks


def test_inline_vars_labels_on_separate_lines(tmp_path: Path):
    tasks_file = tmp_path / "tasks.yaml"
    tasks_file.write_text("""\
- name: Create data directories
  ansible.builtin.file:
    path: /tmp/test
    state: directory
    owner: '{{ vars["myuid"] }}'
    group: '{{ vars["myuid"] }}'
    mode: "0755"
""")

    dicts = load_yaml_file(str(tasks_file))
    tasks = parse_tasks(dicts, str(tasks_file))

    diags = check(tasks[0])
    assert len(diags) == 1

    labels = diags[0].labels
    assert len(labels) == 2
    assert labels[0].line != labels[1].line
    assert labels[0].line == 4
    assert labels[1].line == 5
