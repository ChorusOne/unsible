from tests.helpers import build_from_dicts
from unsible.errors import Err, Ok
from unsible.plan_builder import PlanBuilder


def test_set_fact_in_block_visible_after_block(tmp_path):
    tasks = [
        {"block": [{"set_fact": {"inner_var": "hello"}}]},
        {"debug": {"msg": "{{ inner_var }}"}},
    ]
    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error}"
    assert result.value.tasks[1].args.msg == "hello"


def test_include_vars_in_include_tasks_persists(tmp_path):
    vars_dir = tmp_path / "vars"
    vars_dir.mkdir()
    (vars_dir / "data.yml").write_text("my_var: value_from_include\n")

    included_file = tmp_path / "load_vars.yml"
    included_file.write_text("- include_vars: data.yml\n")

    tasks = [
        {"include_tasks": "load_vars.yml"},
        {"debug": {"msg": "{{ my_var }}"}},
    ]
    builder = PlanBuilder("localhost", {}, {}, str(tmp_path), {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Ok), f"Build failed: {result.error}"
    assert result.value.tasks[1].args.msg == "value_from_include"


def test_task_vars_still_isolated():
    tasks = [
        {"vars": {"local_var": "scoped"}, "debug": {"msg": "{{ local_var }}"}},
        {"debug": {"msg": "{{ local_var }}"}},
    ]
    builder = PlanBuilder("localhost", {}, {}, ".", {}, False, {}, frozenset(), [], ".")
    result = build_from_dicts(builder, tasks)
    assert isinstance(result, Err), "Expected build to fail due to undefined local_var"
    assert "Undefined" in str(result.error)
