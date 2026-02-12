from unsible.inventory import Inventory
from unsible.lints import get_active_lints
from unsible.validation_runner import parse_playbook_plays, prepare_play


def test_prepare_play_with_templated_hosts_from_extra_vars(tmp_path):
    playbook = tmp_path / "test.yaml"
    playbook.write_text(
        """
- name: Test templated hosts
  hosts:
    - "{{ target_host }}"
  tasks:
    - name: Test task
      debug:
        msg: "Hello"
"""
    )

    hosts = {"host1", "host2", "host3"}
    groups = {"all": ["host1", "host2", "host3"]}
    inv = Inventory(hosts=hosts, groups=groups)

    lints = get_active_lints(frozenset())
    plays = list(parse_playbook_plays(str(playbook), lints))
    assert len(plays) == 1

    extra_vars = {"target_host": "host2"}
    prepared = prepare_play(plays[0], inv, extra_vars)

    assert prepared is not None
    assert prepared.play_hosts == {"host2"}
    assert prepared.host_count == 1


def test_prepare_play_with_multiple_templated_hosts(tmp_path):
    playbook = tmp_path / "test.yaml"
    playbook.write_text(
        """
- name: Test multiple templated hosts
  hosts:
    - "{{ from }}"
    - "{{ to }}"
  tasks:
    - name: Test task
      debug:
        msg: "Hello"
"""
    )

    hosts = {"host01", "host02", "host03"}
    groups = {"all": ["host01", "host02", "host03"]}
    inv = Inventory(hosts=hosts, groups=groups)

    lints = get_active_lints(frozenset())
    plays = list(parse_playbook_plays(str(playbook), lints))
    assert len(plays) == 1

    extra_vars = {"from": "host03", "to": "host01"}
    prepared = prepare_play(plays[0], inv, extra_vars)

    assert prepared is not None
    assert prepared.play_hosts == {"host01", "host03"}
    assert prepared.host_count == 2


def test_prepare_play_without_extra_vars_still_works(tmp_path):
    playbook = tmp_path / "test.yaml"
    playbook.write_text(
        """
- name: Test static hosts
  hosts:
    - host1
    - host2
  tasks:
    - name: Test task
      debug:
        msg: "Hello"
"""
    )

    hosts = {"host1", "host2", "host3"}
    groups = {"all": ["host1", "host2", "host3"]}
    inv = Inventory(hosts=hosts, groups=groups)

    lints = get_active_lints(frozenset())
    plays = list(parse_playbook_plays(str(playbook), lints))
    assert len(plays) == 1

    prepared = prepare_play(plays[0], inv)

    assert prepared is not None
    assert prepared.play_hosts == {"host1", "host2"}
    assert prepared.host_count == 2


def test_prepare_play_templated_host_not_in_inventory(tmp_path):
    playbook = tmp_path / "test.yaml"
    playbook.write_text(
        """
- name: Test templated host not in inventory
  hosts:
    - "{{ target_host }}"
  tasks:
    - name: Test task
      debug:
        msg: "Hello"
"""
    )

    hosts = {"host1", "host2"}
    groups = {"all": ["host1", "host2"]}
    inv = Inventory(hosts=hosts, groups=groups)

    lints = get_active_lints(frozenset())
    plays = list(parse_playbook_plays(str(playbook), lints))
    assert len(plays) == 1

    extra_vars = {"target_host": "nonexistent"}
    prepared = prepare_play(plays[0], inv, extra_vars)

    assert prepared is None
