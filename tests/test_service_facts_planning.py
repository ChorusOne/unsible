import yaml

from tests.helpers import build_from_dicts
from unsible.errors import Err, Ok
from unsible.plan_builder import PlanBuilder


def test_service_facts_registers_services_var():
    playbook_content = """
- name: Gather service facts
  service_facts:

- name: Use services variable
  debug:
    msg: "{{ services }}"
"""

    tasks = yaml.safe_load(playbook_content)
    host_vars = {"localhost": {"ansible_host": "localhost"}}
    builder = PlanBuilder(
        host="localhost",
        host_vars=host_vars,
        group_vars={},
        playbook_dir=".",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Plan building failed: {result.error}"
    assert len(result.value.tasks) == 2


def test_service_facts_in_when_clause():
    playbook_content = """
- name: Gather service facts
  service_facts:

- name: Conditional task based on services
  debug:
    msg: "Checking services"
  when: '"sshd.service" in services'
"""

    tasks = yaml.safe_load(playbook_content)
    host_vars = {"localhost": {"ansible_host": "localhost"}}
    builder = PlanBuilder(
        host="localhost",
        host_vars=host_vars,
        group_vars={},
        playbook_dir=".",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Plan building failed: {result.error}"
    assert len(result.value.tasks) == 2


def test_service_facts_with_ansible_builtin_prefix():
    playbook_content = """
- name: Gather service facts
  ansible.builtin.service_facts:

- name: Use services variable
  debug:
    msg: "{{ services }}"
"""

    tasks = yaml.safe_load(playbook_content)
    host_vars = {"localhost": {"ansible_host": "localhost"}}
    builder = PlanBuilder(
        host="localhost",
        host_vars=host_vars,
        group_vars={},
        playbook_dir=".",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Plan building failed: {result.error}"
    assert len(result.value.tasks) == 2


def test_service_facts_in_block():
    playbook_content = """
- name: Block with service_facts
  block:
    - name: Gather service facts
      service_facts:

    - name: Use services variable
      debug:
        msg: "{{ services }}"
"""

    tasks = yaml.safe_load(playbook_content)
    host_vars = {"localhost": {"ansible_host": "localhost"}}
    builder = PlanBuilder(
        host="localhost",
        host_vars=host_vars,
        group_vars={},
        playbook_dir=".",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Plan building failed: {result.error}"
