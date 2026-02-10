import pytest

from tests.helpers import build_from_dicts
from unsible.plan_builder import PlanBuilder


@pytest.fixture
def builder():
    host_vars = {"localhost": {}}
    group_vars = {}
    return PlanBuilder("localhost", host_vars, group_vars, ".", {}, False, {}, frozenset(), [], ".")


def test_omit_filter_with_undefined_variable(builder):
    tasks = [{"debug": {"msg": "{{ undefined|default(omit) }}"}}]

    plan = build_from_dicts(builder, tasks).value

    assert len(plan.tasks) == 1
    assert plan.tasks[0].args.msg == "No message"
