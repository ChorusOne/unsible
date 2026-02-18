import pytest
from yaml import Mark

from tests.helpers import _mark_recursive, build_from_dicts, make_builder
from unsible.errors import Ok
from unsible.plan_builder import HandlerRegistry, PlanBuilder
from unsible.task_def import (
    HandlerTaskDef,
    IncludeRoleDef,
    parse_handlers,
)
from unsible.task_types import ResolvedHandler
from unsible.validation_runner import parse_playbook_plays

_DUMMY_MARK = Mark("test", 0, 0, 0, None, 0)


def _md(d):
    return _mark_recursive(d)


def _make_handler_defs(handler_dicts: list[dict], source_file: str = "(test)") -> list[HandlerTaskDef]:
    marked = [_md(h) for h in handler_dicts]
    return parse_handlers(marked, source_file)


def _builder_with_handlers(handler_dicts: list[dict], source_file: str = "(test)") -> PlanBuilder:
    handler_defs = _make_handler_defs(handler_dicts, source_file)
    host_vars = {"localhost": {"http_port": 8080}}
    return make_builder(
        "localhost", host_vars, {}, ".", {}, False, {}, frozenset(), [], ".", play_handlers=handler_defs
    )


def test_parse_handler_basic():
    defs = _make_handler_defs(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    assert len(defs) == 1
    assert defs[0].name == "restart nginx"
    assert defs[0].module == "service"
    assert defs[0].listen == []


def test_parse_handler_with_listen():
    defs = _make_handler_defs(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}, "listen": "restart web"},
        ]
    )
    assert defs[0].listen == ["restart web"]


def test_handler_name_required():
    with pytest.raises(ValueError, match="Handler must have a name"):
        _make_handler_defs(
            [
                {"service": {"name": "nginx", "state": "restarted"}},
            ]
        )


def test_handler_module_required():
    with pytest.raises(ValueError, match="Could not determine module"):
        _make_handler_defs(
            [
                {"name": "restart nginx"},
            ]
        )


def test_notify_extracted_from_task():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [
            {"name": "install nginx", "apt": {"name": "nginx"}, "notify": "restart nginx"},
        ],
    )
    assert isinstance(result, Ok)
    assert result.value.tasks[0].notify == ["restart nginx"]


def test_notify_list_extracted():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
            {"name": "restart php", "service": {"name": "php-fpm", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [
            {
                "name": "update config",
                "copy": {"dest": "/etc/nginx/nginx.conf"},
                "notify": ["restart nginx", "restart php"],
            },
        ],
    )
    assert isinstance(result, Ok)
    assert result.value.tasks[0].notify == ["restart nginx", "restart php"]


def test_unknown_handler_produces_warning():
    builder = _builder_with_handlers([])
    result = build_from_dicts(
        builder,
        [
            {"name": "install nginx", "apt": {"name": "nginx"}, "notify": "restart nginx"},
        ],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "unknown handler" in w.message.lower()]
    assert len(warnings) == 1
    assert "restart nginx" in warnings[0].message


def test_known_handler_no_warning():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [
            {"name": "install nginx", "apt": {"name": "nginx"}, "notify": "restart nginx"},
        ],
    )
    assert isinstance(result, Ok)
    handler_warnings = [w for w in result.value.warnings if "unknown handler" in w.message.lower()]
    assert len(handler_warnings) == 0


def test_handlers_in_execution_plan():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [
            {"debug": {"msg": "hello"}},
        ],
    )
    assert isinstance(result, Ok)
    assert len(result.value.handlers) == 1
    h = result.value.handlers[0]
    assert isinstance(h, ResolvedHandler)
    assert h.name == "restart nginx"
    assert h.module == "service"


def test_listen_topic_resolves():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}, "listen": "restart web"},
            {"name": "restart varnish", "service": {"name": "varnish", "state": "restarted"}, "listen": "restart web"},
        ]
    )
    result = build_from_dicts(
        builder,
        [
            {"name": "update config", "copy": {"dest": "/etc/foo"}, "notify": "restart web"},
        ],
    )
    assert isinstance(result, Ok)
    handler_warnings = [w for w in result.value.warnings if "unknown handler" in w.message.lower()]
    assert len(handler_warnings) == 0


def test_listen_topic_unknown_produces_warning():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}, "listen": "restart web"},
        ]
    )
    result = build_from_dicts(
        builder,
        [
            {"name": "update config", "copy": {"dest": "/etc/foo"}, "notify": "restart something else"},
        ],
    )
    assert isinstance(result, Ok)
    handler_warnings = [w for w in result.value.warnings if "unknown handler" in w.message.lower()]
    assert len(handler_warnings) == 1


def test_duplicate_handler_same_file_warns():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
            {"name": "restart nginx", "service": {"name": "nginx", "state": "reloaded"}},
        ]
    )
    result = build_from_dicts(builder, [{"debug": {"msg": "hello"}}])
    assert isinstance(result, Ok)
    dup_warnings = [w for w in result.value.warnings if "registered twice" in w.message]
    assert len(dup_warnings) == 1


def test_duplicate_handler_different_file_warns():
    handler1 = _make_handler_defs(
        [{"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}}],
        source_file="roles/a/handlers/main.yml",
    )
    handler2 = _make_handler_defs(
        [{"name": "restart nginx", "service": {"name": "nginx", "state": "reloaded"}}],
        source_file="roles/b/handlers/main.yml",
    )
    host_vars = {"localhost": {}}
    builder = make_builder(
        "localhost", host_vars, {}, ".", {}, False, {}, frozenset(), [], ".", play_handlers=handler1 + handler2
    )
    result = build_from_dicts(builder, [{"debug": {"msg": "hello"}}])
    assert isinstance(result, Ok)
    hygiene_warnings = [w for w in result.value.warnings if "Two handlers with the same name" in w.message]
    assert len(hygiene_warnings) == 1
    assert hygiene_warnings[0].location.source_file == "roles/a/handlers/main.yml"
    assert len(hygiene_warnings[0].notes) == 1
    assert hygiene_warnings[0].notes[0].file_path == "roles/b/handlers/main.yml"


def test_handler_registry_find_by_name():
    registry = HandlerRegistry()
    defs = _make_handler_defs(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    registry.register(defs[0])
    found = registry.find_handlers("restart nginx")
    assert len(found) == 1
    assert found[0].name == "restart nginx"


def test_handler_registry_find_by_listen():
    registry = HandlerRegistry()
    defs = _make_handler_defs(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}, "listen": "restart web"},
            {"name": "restart varnish", "service": {"name": "varnish", "state": "restarted"}, "listen": "restart web"},
        ]
    )
    for d in defs:
        registry.register(d)
    found = registry.find_handlers("restart web")
    assert len(found) == 2


def test_handler_registry_name_takes_priority_over_listen():
    registry = HandlerRegistry()
    defs = _make_handler_defs(
        [
            {"name": "restart web", "service": {"name": "nginx", "state": "restarted"}},
            {"name": "restart varnish", "service": {"name": "varnish", "state": "restarted"}, "listen": "restart web"},
        ]
    )
    for d in defs:
        registry.register(d)
    found = registry.find_handlers("restart web")
    assert len(found) == 1
    assert found[0].name == "restart web"


def test_handler_registry_validate_notify():
    registry = HandlerRegistry()
    defs = _make_handler_defs(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    registry.register(defs[0])
    assert registry.validate_notify(["restart nginx"]) == []
    assert registry.validate_notify(["restart apache"]) == ["restart apache"]
    assert registry.validate_notify(["restart nginx", "restart apache"]) == ["restart apache"]


def test_no_notify_field_gives_empty_list():
    builder = _builder_with_handlers([])
    result = build_from_dicts(
        builder,
        [
            {"debug": {"msg": "hello"}},
        ],
    )
    assert isinstance(result, Ok)
    assert result.value.tasks[0].notify == []


def test_templated_handler_name_warns():
    builder = _builder_with_handlers(
        [
            {"name": "restart {{ service_name }}", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(builder, [{"debug": {"msg": "hello"}}])
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "brittle" in w.message]
    assert len(warnings) == 1


def test_handler_with_role():
    defs = _make_handler_defs(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    defs[0] = HandlerTaskDef(
        name=defs[0].name,
        module=defs[0].module,
        module_key=defs[0].module_key,
        module_args=defs[0].module_args,
        source_file=defs[0].source_file,
        role="nginx",
        _raw_dict=defs[0]._raw_dict,
    )
    host_vars = {"localhost": {}}
    builder = make_builder("localhost", host_vars, {}, ".", {}, False, {}, frozenset(), [], ".", play_handlers=defs)
    result = build_from_dicts(builder, [{"debug": {"msg": "hello"}}])
    assert isinstance(result, Ok)
    assert result.value.handlers[0].role == "nginx"


def test_include_role_loads_handlers(tmp_path):
    roles_dir = tmp_path / "roles" / "myrole"
    (roles_dir / "tasks").mkdir(parents=True)
    (roles_dir / "handlers").mkdir(parents=True)
    (roles_dir / "tasks" / "main.yml").write_text(
        "- name: install pkg\n  debug:\n    msg: installing\n  notify: restart svc\n"
    )
    (roles_dir / "handlers" / "main.yml").write_text(
        "- name: restart svc\n  service:\n    name: mysvc\n    state: restarted\n"
    )
    playbook = tmp_path / "site.yml"
    playbook.write_text("- hosts: localhost\n  tasks:\n    - include_role:\n        name: myrole\n")

    parsed_plays = list(parse_playbook_plays(str(playbook), []))
    assert len(parsed_plays) == 1

    role_task = parsed_plays[0].parsed_tasks[0]
    assert isinstance(role_task, IncludeRoleDef)
    handler_names = [h.name for h in role_task.handlers]
    assert "restart svc" in handler_names


def test_notify_before_role_handler_warns(tmp_path):
    for role_name in ("role_a", "role_b"):
        (tmp_path / "roles" / role_name / "tasks").mkdir(parents=True)
        (tmp_path / "roles" / role_name / "handlers").mkdir(parents=True)

    (tmp_path / "roles" / "role_a" / "tasks" / "main.yml").write_text(
        "- name: do something\n  debug:\n    msg: hi\n  notify: restart svc\n"
    )
    (tmp_path / "roles" / "role_a" / "handlers" / "main.yml").write_text("[]")

    (tmp_path / "roles" / "role_b" / "tasks" / "main.yml").write_text("- name: other task\n  debug:\n    msg: hi\n")
    (tmp_path / "roles" / "role_b" / "handlers" / "main.yml").write_text(
        "- name: restart svc\n  service:\n    name: mysvc\n    state: restarted\n"
    )

    host_vars = {"localhost": {}}
    builder = make_builder("localhost", host_vars, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(
        builder,
        [
            {"include_role": {"name": "role_a"}},
            {"include_role": {"name": "role_b"}},
        ],
    )
    assert isinstance(result, Ok)
    unknown = [w for w in result.value.warnings if "unknown handler" in w.message.lower()]
    assert len(unknown) == 1
    assert "restart svc" in unknown[0].message


def test_notify_after_role_handler_no_warning(tmp_path):
    for role_name in ("role_a", "role_b"):
        (tmp_path / "roles" / role_name / "tasks").mkdir(parents=True)
        (tmp_path / "roles" / role_name / "handlers").mkdir(parents=True)

    (tmp_path / "roles" / "role_a" / "tasks" / "main.yml").write_text("- name: other task\n  debug:\n    msg: hi\n")
    (tmp_path / "roles" / "role_a" / "handlers" / "main.yml").write_text(
        "- name: restart svc\n  service:\n    name: mysvc\n    state: restarted\n"
    )

    (tmp_path / "roles" / "role_b" / "tasks" / "main.yml").write_text(
        "- name: do something\n  debug:\n    msg: hi\n  notify: restart svc\n"
    )
    (tmp_path / "roles" / "role_b" / "handlers" / "main.yml").write_text("[]")

    host_vars = {"localhost": {}}
    builder = make_builder("localhost", host_vars, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(
        builder,
        [
            {"include_role": {"name": "role_a"}},
            {"include_role": {"name": "role_b"}},
        ],
    )
    assert isinstance(result, Ok)
    unknown = [w for w in result.value.warnings if "unknown handler" in w.message.lower()]
    assert len(unknown) == 0


def test_templated_notify_with_loop():
    builder = _builder_with_handlers(
        [
            {"name": "Restart memcached", "service": {"name": "memcached", "state": "restarted"}},
            {"name": "Restart apache", "service": {"name": "apache", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [
            {
                "name": "Template services",
                "copy": {"src": "{{ item }}.conf", "dest": "/etc/systemd/system/{{ item }}.service"},
                "notify": "Restart {{ item }}",
                "loop": ["memcached", "apache"],
            },
        ],
    )
    assert isinstance(result, Ok)
    unknown_handler_warnings = [w for w in result.value.warnings if "unknown handler" in w.message.lower()]
    assert len(unknown_handler_warnings) == 0


def test_unnotified_handler_warns():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(builder, [{"debug": {"msg": "hello"}}])
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "never notified" in w.message]
    assert len(warnings) == 1
    assert "restart nginx" in warnings[0].message


def test_notified_handler_no_unnotified_warning():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [{"apt": {"name": "nginx"}, "notify": "restart nginx"}],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "never notified" in w.message]
    assert len(warnings) == 0


def test_handler_with_listen_notified_by_name_no_warning():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}, "listen": "restart web"},
        ]
    )
    result = build_from_dicts(
        builder,
        [{"apt": {"name": "nginx"}, "notify": "restart nginx"}],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "never notified" in w.message]
    assert len(warnings) == 0


def test_unnotified_handler_via_listen_no_warning():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}, "listen": "restart web"},
        ]
    )
    result = build_from_dicts(
        builder,
        [{"apt": {"name": "nginx"}, "notify": "restart web"}],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "never notified" in w.message]
    assert len(warnings) == 0


def test_handler_notify_counts_as_notified():
    builder = _builder_with_handlers(
        [
            {"name": "reload nginx", "service": {"name": "nginx", "state": "reloaded"}, "notify": "flush handlers"},
            {"name": "flush handlers", "debug": {"msg": "flushing"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [{"apt": {"name": "nginx"}, "notify": "reload nginx"}],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "never notified" in w.message]
    assert len(warnings) == 0


def test_templated_notify_suppresses_unnotified_warning():
    handler_defs = _make_handler_defs([{"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}}])
    host_vars = {"localhost": {"service": "nginx"}}
    builder = make_builder(
        "localhost", host_vars, {}, ".", {}, False, {}, frozenset(), [], ".", play_handlers=handler_defs
    )
    result = build_from_dicts(
        builder,
        [{"apt": {"name": "nginx"}, "notify": "restart {{ service }}"}],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "never notified" in w.message]
    assert len(warnings) == 0


def test_templated_handler_name_skipped_for_unnotified():
    builder = _builder_with_handlers(
        [
            {"name": "restart {{ service_name }}", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(builder, [{"debug": {"msg": "hello"}}])
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "never notified" in w.message]
    assert len(warnings) == 0


def test_handler_with_notify_warns():
    builder = _builder_with_handlers(
        [
            {"name": "reload nginx", "service": {"name": "nginx", "state": "reloaded"}, "notify": "flush handlers"},
            {"name": "flush handlers", "debug": {"msg": "flushing"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [{"apt": {"name": "nginx"}, "notify": "reload nginx"}],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "should not notify" in w.message]
    assert len(warnings) == 1
    assert warnings[0].location.task_name == "reload nginx"


def test_handler_with_when_warns():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}, "when": "http_port == 8080"},
        ]
    )
    result = build_from_dicts(
        builder,
        [{"apt": {"name": "nginx"}, "notify": "restart nginx"}],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "silently skipped" in w.message]
    assert len(warnings) == 1
    assert warnings[0].location.task_name == "restart nginx"


def test_handler_without_when_no_warn():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [{"apt": {"name": "nginx"}, "notify": "restart nginx"}],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "silently skipped" in w.message]
    assert len(warnings) == 0


def test_handler_without_notify_no_warn():
    builder = _builder_with_handlers(
        [
            {"name": "reload nginx", "service": {"name": "nginx", "state": "reloaded"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [{"apt": {"name": "nginx"}, "notify": "reload nginx"}],
    )
    assert isinstance(result, Ok)
    warnings = [w for w in result.value.warnings if "should not notify" in w.message]
    assert len(warnings) == 0


def test_templated_notify_with_vars():
    builder = _builder_with_handlers(
        [
            {"name": "restart nginx", "service": {"name": "nginx", "state": "restarted"}},
        ]
    )
    result = build_from_dicts(
        builder,
        [
            {
                "name": "Configure service",
                "copy": {"dest": "/etc/foo.conf"},
                "vars": {"service": "nginx"},
                "notify": "restart {{ service }}",
            },
        ],
    )
    assert isinstance(result, Ok)
    assert result.value.tasks[0].notify == ["restart nginx"]
    unknown_handler_warnings = [w for w in result.value.warnings if "unknown handler" in w.message.lower()]
    assert len(unknown_handler_warnings) == 0
