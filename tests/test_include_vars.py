from tests.helpers import build_from_dicts
from unsible.errors import Err, Ok
from unsible.modules.include_vars import IncludeVarsArgs
from unsible.plan_builder import PlanBuilder


def test_include_vars_simple(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "defaults.yml").write_text("app_name: myapp\napp_port: 8080\n")

    tasks = [{"include_vars": "defaults.yml"}, {"debug": {"msg": "App {{ app_name }} on port {{ app_port }}"}}]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert len(plan.tasks) == 2

    assert plan.tasks[0].module == "include_vars"
    assert isinstance(plan.tasks[0].args, IncludeVarsArgs)
    assert plan.tasks[0].args.vars == {"app_name": "myapp", "app_port": 8080}

    assert plan.tasks[1].module == "debug"
    assert plan.tasks[1].args.msg == "App myapp on port 8080"


def test_include_vars_dict_format(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "config.yml").write_text("db_host: localhost\ndb_port: 5432\n")

    tasks = [{"include_vars": {"file": "config.yml"}}, {"debug": {"var": "db_host"}}]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[0].args.vars == {"db_host": "localhost", "db_port": 5432}


def test_include_vars_playbook_relative(tmp_path):
    (tmp_path / "data.yml").write_text("value: 42\n")

    tasks = [{"include_vars": "data.yml"}, {"debug": {"msg": "Value is {{ value }}"}}]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    assert result.value.tasks[0].args.vars == {"value": 42}
    assert result.value.tasks[1].args.msg == "Value is 42"


def test_include_vars_multiple_files(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "app.yml").write_text("app_name: testapp\n")
    (vars_dir / "db.yml").write_text("db_name: testdb\n")

    tasks = [
        {"include_vars": "app.yml"},
        {"include_vars": "db.yml"},
        {"debug": {"msg": "{{ app_name }} uses {{ db_name }}"}},
    ]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value
    assert plan.tasks[0].args.vars == {"app_name": "testapp"}
    assert plan.tasks[1].args.vars == {"db_name": "testdb"}
    assert plan.tasks[2].args.msg == "testapp uses testdb"


def test_include_vars_with_static_template_in_path(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "config_prod.yml").write_text("env: production\n")

    tasks = [{"include_vars": "config_{{ env_type }}.yml"}]

    builder = PlanBuilder(
        "localhost", {"localhost": {"env_type": "prod"}}, {}, str(tmp_path), {}, False, {}, frozenset(), [], "."
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    assert result.value.tasks[0].args.vars == {"env": "production"}


def test_include_vars_file_not_found(tmp_path):
    tasks = [{"include_vars": "missing.yml"}]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err)
    assert "Variables file not found: missing.yml" in result.error.message


def test_include_vars_invalid_yaml(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "bad.yml").write_text("invalid: yaml: syntax:\n")

    tasks = [{"include_vars": "bad.yml"}]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err)


def test_include_vars_non_dict_content(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "list.yml").write_text("- item1\n- item2\n")

    tasks = [{"include_vars": "list.yml"}]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err)
    assert "must contain a dictionary" in result.error.message


def test_include_vars_runtime_dependent_path(tmp_path):
    tasks = [{"command": "echo test", "register": "result"}, {"include_vars": "config_{{ result.stdout }}.yml"}]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Err)
    assert "runtime-dependent file path not supported" in result.error.message


def test_include_vars_in_block(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "data.yml").write_text("x: 10\n")

    tasks = [{"block": [{"include_vars": "data.yml"}, {"debug": {"msg": "x = {{ x }}"}}]}]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    block_task = result.value.tasks[0]
    assert block_task.module == "block"
    assert len(block_task.args.tasks) == 2
    assert block_task.args.tasks[0].module == "include_vars"
    assert block_task.args.tasks[1].module == "debug"


def test_include_vars_with_when_clause(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "data.yml").write_text("enabled: true\n")

    tasks = [{"include_vars": "data.yml", "when": "load_vars"}]

    builder = PlanBuilder(
        "localhost", {"localhost": {"load_vars": True}}, {}, str(tmp_path), {}, False, {}, frozenset(), [], "."
    )
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    assert result.value.tasks[0].when is True


def test_include_vars_vars_available_in_subsequent_tasks(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "config.yml").write_text("base_path: /opt/app\n")

    tasks = [
        {"include_vars": "config.yml"},
        {"debug": {"msg": "Path: {{ base_path }}"}},
        {"debug": {"msg": "Binary: {{ base_path }}/bin"}},
        {"set_fact": {"full_path": "{{ base_path }}/data"}},
        {"debug": {"msg": "{{ full_path }}"}},
    ]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value

    assert plan.tasks[1].args.msg == "Path: /opt/app"
    assert plan.tasks[2].args.msg == "Binary: /opt/app/bin"
    assert plan.tasks[3].args.facts == {"full_path": "/opt/app/data"}


def test_include_vars_undefined_to_defined(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "data.yml").write_text("my_var: hello\n")

    tasks = [
        {"debug": {"msg": "Before: {% if my_var is defined %}defined{% else %}undefined{% endif %}"}},
        {"include_vars": "data.yml"},
        {"debug": {"msg": "After: {% if my_var is defined %}defined{% else %}undefined{% endif %}"}},
        {"debug": {"msg": "Value: {{ my_var }}"}},
    ]

    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)

    assert isinstance(result, Ok)
    plan = result.value

    assert plan.tasks[0].args.msg == "Before: undefined"
    assert plan.tasks[2].args.msg == "After: defined"
    assert plan.tasks[3].args.msg == "Value: hello"
