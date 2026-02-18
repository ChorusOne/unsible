from tests.helpers import build_from_dicts, make_builder
from unsible.errors import Err, Ok


def test_nested_field_access_on_static_dict_should_fail():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "{{ a.b }}"},
            "vars": {"a": {"not_b": 5}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err), "Should fail because a.b doesn't exist, only a.not_b exists"
    error_msg = str(result.error)
    assert "a.b" in error_msg or "field" in error_msg.lower()


def test_nested_field_access_on_static_dict_valid_field_should_succeed():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "{{ a.not_b }}"},
            "vars": {"a": {"not_b": 5}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should succeed because a.not_b exists"
    plan = result.value
    assert plan.tasks[0].args.msg == 5


def test_deeply_nested_field_access_should_validate():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "{{ config.db.host }}"},
            "vars": {"config": {"db": {"port": 5432, "user": "admin"}}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err), "Should fail because config.db.host doesn't exist"


def test_top_level_field_exists_but_not_nested():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "{{ user.name }}"},
            "vars": {"user": {"email": "test@example.com", "age": 30}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err), "Should fail because user.name doesn't exist"


def test_optional_field_with_is_not_defined_should_succeed():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "test"},
            "when": "(item.group is not defined) or (item.group in group_names)",
            "vars": {"item": {"name": "test", "port": 80}, "group_names": ["web"]},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should succeed because item.group is tested with 'is not defined'"


def test_optional_field_with_default_should_succeed():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "{{ item.description | default('No description') }}"},
            "vars": {"item": {"name": "test", "port": 80}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should succeed because item.description has a default filter"
    plan = result.value
    assert plan.tasks[0].args.msg == "No description"


def test_dict_items_method_should_work():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "{{ my_dict.items() | list }}"},
            "vars": {"my_dict": {"key1": "value1", "key2": "value2"}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should succeed because .items() is a valid dict method"


def test_dict_keys_method_should_work():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": "{{ my_dict.keys() | list }}"},
            "vars": {"my_dict": {"key1": "value1", "key2": "value2"}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should succeed because .keys() is a valid dict method"


def test_bracket_access_on_static_dict_should_fail():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": '{{ a["b"] }}'},
            "vars": {"a": {"not_b": 5}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err), "Should fail because a['b'] doesn't exist, only a.not_b exists"
    error_msg = str(result.error)
    assert "a.b" in error_msg or "field" in error_msg.lower()


def test_bracket_access_on_static_dict_valid_field_should_succeed():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": '{{ a["not_b"] }}'},
            "vars": {"a": {"not_b": 5}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should succeed because a['not_b'] exists"
    plan = result.value
    assert plan.tasks[0].args.msg == 5


def test_deeply_nested_bracket_access_should_validate():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": '{{ config["db"]["host"] }}'},
            "vars": {"config": {"db": {"port": 5432, "user": "admin"}}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err), "Should fail because config['db']['host'] doesn't exist"


def test_mixed_dot_and_bracket_access_should_validate():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": '{{ config.db["host"] }}'},
            "vars": {"config": {"db": {"port": 5432, "user": "admin"}}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err), "Should fail because config.db['host'] doesn't exist"


def test_bracket_access_with_default_should_succeed():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "debug": {"msg": '{{ item["description"] | default("No description") }}'},
            "vars": {"item": {"name": "test", "port": 80}},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), "Should succeed because item['description'] has a default filter"
    plan = result.value
    assert plan.tasks[0].args.msg == "No description"


def test_dict_items_on_indirected_dict_var():
    builder = make_builder(
        host="localhost",
        host_vars={},
        group_vars={"config": {"base": "localhost", "port": 389}},
        playbook_dir="/tmp",
        groups={},
        check_mode=False,
        extra_vars={},
        safe_lookup_plugins=frozenset(),
        lints=[],
        inventory_dir=".",
    )

    tasks = [
        {
            "vars": {"my_config": "{{ config }}"},
            "debug": {"msg": "{{ my_config.items() | list | length }}"},
        }
    ]

    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok), (
        f"Should not flag .items() on an indirected dict var: {result.error if isinstance(result, Err) else ''}"
    )
