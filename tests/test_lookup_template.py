from pathlib import Path

import pytest

from unsible.plan_builder import PlanBuilder


@pytest.fixture
def temp_dir(tmp_path):
    return str(tmp_path)


def test_lookup_template_basic(temp_dir):
    # Create templates directory
    templates_dir = Path(temp_dir) / "templates"
    templates_dir.mkdir()

    # Create a test template
    template_file = templates_dir / "test.j2"
    template_file.write_text("Hello {{ test_var }}!")

    # Create PlanBuilder
    host_vars = {"localhost": {"test_var": "World"}}
    group_vars = {}
    groups = {"all": ["localhost"]}

    builder = PlanBuilder(
        host="localhost",
        host_vars=host_vars,
        group_vars=group_vars,
        playbook_dir=temp_dir,
        groups=groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    builder.ctx.current_task_def = {}
    result = builder.ctx._do_lookup("template", "test.j2")
    assert result == "Hello World!"


def test_lookup_template_with_inventory_vars(temp_dir):
    templates_dir = Path(temp_dir) / "templates"
    templates_dir.mkdir()

    template_file = templates_dir / "inventory.j2"
    template_file.write_text("Host: {{ inventory_hostname }}, IP: {{ ansible_host }}")

    host_vars = {"myhost": {"ansible_host": "192.168.1.10"}}
    group_vars = {}
    groups = {"all": ["myhost"]}

    builder = PlanBuilder(
        host="myhost",
        host_vars=host_vars,
        group_vars=group_vars,
        playbook_dir=temp_dir,
        groups=groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    builder.ctx.current_task_def = {}
    result = builder.ctx._do_lookup("template", "inventory.j2")
    assert result == "Host: myhost, IP: 192.168.1.10"


def test_lookup_template_in_role_templates(temp_dir):
    # Create role templates directory
    role_templates_dir = Path(temp_dir) / "roles" / "myrole" / "templates"
    role_templates_dir.mkdir(parents=True)

    template_file = role_templates_dir / "role_template.j2"
    template_file.write_text("Role template: {{ role_var }}")

    host_vars = {"localhost": {"role_var": "value"}}
    group_vars = {}
    groups = {"all": ["localhost"]}

    builder = PlanBuilder(
        host="localhost",
        host_vars=host_vars,
        group_vars=group_vars,
        playbook_dir=temp_dir,
        groups=groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    builder.ctx.push_scope(role="myrole")
    builder.ctx.current_task_def = {}
    result = builder.ctx._do_lookup("template", "role_template.j2")
    assert result == "Role template: value"
    builder.ctx.pop_scope()


def test_lookup_template_not_found(temp_dir):
    host_vars = {"localhost": {}}
    group_vars = {}
    groups = {"all": ["localhost"]}

    builder = PlanBuilder(
        host="localhost",
        host_vars=host_vars,
        group_vars=group_vars,
        playbook_dir=temp_dir,
        groups=groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    builder.ctx.current_task_def = {}
    with pytest.raises(FileNotFoundError) as exc_info:
        builder.ctx._do_lookup("template", "nonexistent.j2")

    assert "nonexistent.j2" in str(exc_info.value)


def test_lookup_template_with_groups(temp_dir):
    templates_dir = Path(temp_dir) / "templates"
    templates_dir.mkdir()

    template_file = templates_dir / "groups.j2"
    template_file.write_text('{% if "webservers" in groups %}Web group exists{% endif %}')

    host_vars = {"localhost": {}}
    group_vars = {}
    groups = {"all": ["localhost"], "webservers": ["web1", "web2"]}

    builder = PlanBuilder(
        host="localhost",
        host_vars=host_vars,
        group_vars=group_vars,
        playbook_dir=temp_dir,
        groups=groups,
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    builder.ctx.current_task_def = {}
    result = builder.ctx._do_lookup("template", "groups.j2")
    assert result == "Web group exists"
