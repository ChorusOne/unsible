#!/usr/bin/env python3

import pytest
from jinja2 import Environment

from unsible.lib import register_ansible_filters
from unsible.partial_evaluation import (
    AnalyzedCondition,
    AnalyzedValue,
    PartialEvaluator,
)


def extract_vars(template: str, is_expression: bool = False) -> set[str]:
    if is_expression:
        return set(AnalyzedCondition.from_string(template).analysis.all_vars)
    return set(AnalyzedValue.from_string(template).analysis.all_vars)


def extract_var_accesses(template: str) -> dict[str, list[str]]:
    return AnalyzedValue.from_string(template).analysis.get_var_accesses_dict()


def extract_from_value(value) -> set[str]:
    if isinstance(value, str):
        return extract_vars(value)
    elif isinstance(value, dict):
        vars = set()
        for v in value.values():
            vars.update(extract_from_value(v))
        return vars
    elif isinstance(value, list):
        vars = set()
        for item in value:
            vars.update(extract_from_value(item))
        return vars
    return set()


@pytest.fixture
def extractor():
    env = Environment()
    register_ansible_filters(env)
    return PartialEvaluator(env, evaluate_branches=True)


def test_extract_vars_with_changed_test():
    assert extract_vars("binary is changed or config is changed", is_expression=True) == {"binary", "config"}


@pytest.mark.parametrize("name", ["changed", "change"])
def test_changed_result(name):
    env = Environment()
    register_ansible_filters(env)

    evaluate = env.compile_expression(f"result is {name}")

    assert evaluate(result={"changed": True}) is True
    assert evaluate(result={"changed": False}) is False
    assert evaluate(result={}) is False
    assert evaluate(result={"results": [{"changed": False}, {"changed": True}]}) is True
    assert evaluate(result={"changed": False, "results": [{"changed": True}]}) is False


def test_extract_vars_with_custom_filter():
    template = "{{ group_names | intersect(allowed_groups) }}"
    vars = extract_vars(template)

    assert vars == {"group_names", "allowed_groups"}


def test_extract_vars_with_multiple_custom_filters():
    template = "{{ (group_names | intersect(allowed) | unique | sort) }}"
    vars = extract_vars(template)

    assert vars == {"group_names", "allowed"}


def test_extract_vars_with_lookup_function():
    template = "{{ lookup('file', 'ca.pub') }}"
    vars = extract_vars(template)

    assert vars == set()


def test_extract_vars_with_lookup_and_variables():
    template = "@cert-authority * {{ lookup('file', cert_file) }}"
    vars = extract_vars(template)

    assert vars == {"cert_file"}


def test_extract_vars_from_complex_expression():
    template = """{{
        (
            (
                group_names | intersect(authorized_principals_inventory_groups) | list
            ) + [owner_team]
        ) | unique | sort | list
    }}"""

    vars = extract_vars(template)

    assert vars == {"group_names", "authorized_principals_inventory_groups", "owner_team"}


def test_extract_vars_with_b64decode_filter():
    template = "{{ slurp_result.content | b64decode | trim }}"
    vars = extract_vars(template)

    assert vars == {"slurp_result"}


def test_extract_var_accesses_with_custom_filters():
    template = "{{ ssh_key.content | b64decode }}"
    accesses = extract_var_accesses(template)

    assert accesses == {"ssh_key": ["content"]}


def test_extract_from_value_with_custom_filters():
    value = {"name": "test", "items": "{{ my_list | unique }}", "nested": {"field": "{{ another_var }}"}}

    vars = extract_from_value(value)

    assert vars == {"my_list", "another_var"}


def test_expression_extraction_with_custom_filters():
    expression = "group_names | intersect(['web', 'db']) | length > 0"
    vars = extract_vars(expression, is_expression=True)

    assert vars == {"group_names"}


def test_environment_sharing_preserves_globals():
    template = "{{ lookup('file', 'test.txt') }}"
    vars = extract_vars(template)

    assert vars == set()


def test_environment_sharing_preserves_multiple_filters():
    template = "{{ (groups | intersect(allowed) | unique | sort) }}"
    vars = extract_vars(template)

    assert vars == {"groups", "allowed"}


def test_extract_required_vars_with_default_filter(extractor):
    template = "{{ reset_ssh_key_revocation_list | default(False) | bool }}"
    required = extractor.extract_required_vars(template)

    assert required == set()


def test_extract_required_vars_with_is_defined(extractor):
    template = "{% if some_var is defined %}{{ some_var }}{% endif %}"
    required = extractor.extract_required_vars(template)

    assert required == set()


def test_extract_required_vars_without_default(extractor):
    template = "{{ http_port }}"
    required = extractor.extract_required_vars(template)

    assert required == {"http_port"}


def test_extract_required_vars_mixed(extractor):
    template = "{{ required_var }} and {{ optional_var | default('fallback') }}"
    required = extractor.extract_required_vars(template)

    assert required == {"required_var"}


def test_extract_required_vars_with_field_access(extractor):
    template = "{{ result.stdout }}"
    required = extractor.extract_required_vars(template)

    assert required == {"result"}


def test_extract_required_vars_with_field_access_def(extractor):
    template = "{{ result.stdout | default('') }}"
    required = extractor.extract_required_vars(template)

    assert required == set()


def test_extract_required_vars_nested_default(extractor):
    template = "{{ (config.timeout | default(30)) * 1000 }}"
    required = extractor.extract_required_vars(template)

    assert required == set()


def test_extract_required_vars_is_expression(extractor):
    expression = "optional_flag | default(False)"
    required = extractor.extract_required_vars(expression, is_expression=True)

    assert required == set()


def test_extract_required_vars_when_clause_with_default(extractor):
    when_clause = "enable_feature | default(False) | bool"
    required = extractor.extract_required_vars(when_clause, is_expression=True)

    assert required == set()


def test_extract_required_vars_when_clause_without_default(extractor):
    when_clause = "ansible_distribution == 'Ubuntu'"
    required = extractor.extract_required_vars(when_clause, is_expression=True)

    assert required == {"ansible_distribution"}


def test_extract_required_vars_multiple_optional(extractor):
    template = """
    force: {{ reset_list | default(False) | bool }}
    owner: {{ file_owner | default('root') }}
    """
    required = extractor.extract_required_vars(template)

    assert required == set()


def test_extract_required_vars_default_with_required(extractor):
    template = "{{ base_path }}/{{ filename | default('config.yml') }}"
    required = extractor.extract_required_vars(template)

    assert required == {"base_path"}


def test_extract_required_vars_inside_if_block(extractor):
    template = """
    {{ required_var }}
    {% if some_condition %}
        {{ var_in_if }}
    {% endif %}
    """

    required = extractor.extract_required_vars(template)

    assert "required_var" in required
    assert "some_condition" in required
    assert "var_in_if" in required


def test_extract_required_vars_inside_elif_else(extractor):
    template = """
    {% if condition1 %}
        {{ var_in_if }}
    {% elif condition2 %}
        {{ var_in_elif }}
    {% else %}
        {{ var_in_else }}
    {% endif %}
    """

    required = extractor.extract_required_vars(template)

    assert "condition1" in required
    assert "condition2" in required
    assert "var_in_if" in required
    assert "var_in_elif" in required
    assert "var_in_else" in required


def test_extract_required_vars_if_provably_false(extractor):
    template = """
    {% if 'group1' in groups and inventory_hostname in groups['group1'] %}
        {{ undefined_var }}
    {% endif %}
    {{ required_var }}
    """

    context = {"groups": {"group1": ["host1", "host2"]}, "inventory_hostname": "hostname"}

    required = extractor.extract_required_vars(template, context=context)

    assert "undefined_var" not in required
    assert "required_var" in required
    assert "groups" in required
    assert "inventory_hostname" in required


def test_extract_required_vars_if_provably_true(extractor):
    template = """
    {% if some_flag is defined and some_flag %}
        {{ value_in_if }}
    {% else %}
        {{ value_in_else }}
    {% endif %}
    {{ required_var }}
    """

    context = {"some_flag": True}

    required = extractor.extract_required_vars(template, context=context)

    assert "value_in_else" not in required
    assert "required_var" in required
    assert "some_flag" not in required


def test_validate_template_guard_with_unresolvable_flag():
    from unsible.partial_evaluation import _validate_template_vars, analyze_template
    from unsible.resolving_context import ResolvingContext

    env = Environment()
    register_ansible_filters(env)

    template = """
    {% if remote_flag is defined and remote_flag %}
        {{ guarded_var }}
    {% else %}
        {{ fallback_var }}
    {% endif %}
    """

    raw_vars = {
        "remote_flag": "{{ some_ndef_var }}",
        "guarded_var": "{{ another_ndef_var }}",
        "fallback_var": "safe_value",
    }

    ctx = ResolvingContext(raw_vars, {}, env, frozenset())
    analysis = analyze_template(template)

    _warnings, error, _has_runtime = _validate_template_vars(analysis, ctx, frozenset(), {}, evaluate_branches=True)

    assert error is None


def test_extract_required_vars_nested_if_blocks(extractor):
    template = """
    {{ outer_required }}
    {% if outer_condition %}
        {{ var_in_outer_if }}
        {% if inner_condition %}
            {{ var_in_inner_if }}
        {% endif %}
    {% endif %}
    """

    required = extractor.extract_required_vars(template)

    assert "outer_required" in required
    assert "outer_condition" in required
    assert "var_in_outer_if" in required
    assert "inner_condition" in required
    assert "var_in_inner_if" in required


def test_extract_required_vars_is_undefined(extractor):
    when_clause = "skip_fetch_binary is undefined or skip_fetch_binary|bool == false"
    required = extractor.extract_required_vars(when_clause, is_expression=True)

    assert required == set()


def test_extract_required_vars_ternary_no_context(extractor):
    template = "{{ value_a if config.enabled else value_b }}"
    required = extractor.extract_required_vars(template)

    assert required == {"value_a", "value_b", "config"}


def test_extract_required_vars_ternary_condition_true(extractor):
    template = "{{ value_a if config.enabled else value_b }}"
    context = {"config": {"enabled": True}}

    required = extractor.extract_required_vars(template, context=context)

    assert "value_a" in required
    assert "value_b" not in required
    assert "config" in required


def test_extract_required_vars_ternary_condition_false(extractor):
    template = "{{ value_a if config.enabled else value_b }}"
    context = {"config": {"enabled": False}}

    required = extractor.extract_required_vars(template, context=context)

    assert "value_a" not in required
    assert "value_b" in required
    assert "config" in required


def test_extract_required_vars_ternary_chained(extractor):
    template = "{{ value_a if mode == 'a' else value_b if mode == 'b' else value_c }}"
    context = {"mode": "a"}

    required = extractor.extract_required_vars(template, context=context)

    assert "value_a" in required
    assert "value_b" not in required
    assert "value_c" not in required
    assert "mode" in required


def test_extract_required_vars_ternary_chained_second_branch(extractor):
    template = "{{ value_a if mode == 'a' else value_b if mode == 'b' else value_c }}"
    context = {"mode": "b"}

    required = extractor.extract_required_vars(template, context=context)

    assert "value_a" not in required
    assert "value_b" in required
    assert "value_c" not in required
    assert "mode" in required


def test_extract_required_vars_ternary_with_complex_values(extractor):
    template = "{{ config.primary.host if use_primary else config.secondary.host }}"
    context = {"use_primary": True}

    required = extractor.extract_required_vars(template, context=context)

    assert "config" in required
    assert "use_primary" in required


def test_extract_required_vars_ternary_nested_in_string(extractor):
    template = "Server: {{ primary_host if is_prod else backup_host }}"
    context = {"is_prod": False}

    required = extractor.extract_required_vars(template, context=context)

    assert "primary_host" not in required
    assert "backup_host" in required
    assert "is_prod" in required


def test_extract_required_vars_ternary_with_undefined_condition_var(extractor):
    template = "{{ value_a if some_flag else value_b }}"
    context = {}

    required = extractor.extract_required_vars(template, context=context)

    assert "value_a" in required
    assert "value_b" in required
    assert "some_flag" in required


def test_extract_vars_with_set_outside_if():
    template = """
    {% set local_var = source_var | unique %}
    {{ local_var }}
    {{ another_var }}
    """
    vars = extract_vars(template)

    assert "source_var" in vars
    assert "another_var" in vars
    assert "local_var" not in vars


def test_extract_vars_with_set_inside_if():
    template = """
    {% if some_condition %}
        {% set temp_result = input_var | sort %}
        {{ temp_result }}
    {% endif %}
    {{ external_var }}
    """
    vars = extract_vars(template)

    assert "some_condition" in vars
    assert "input_var" in vars
    assert "external_var" in vars
    assert "temp_result" not in vars


def test_extract_required_vars_with_set(extractor):
    template = """
    {% set computed = base_value * 2 %}
    {{ computed }}
    {{ required_var }}
    """
    required = extractor.extract_required_vars(template)

    assert "base_value" in required
    assert "required_var" in required
    assert "computed" not in required


def test_extract_var_accesses_with_set():
    template = """
    {% set local_obj = source.data %}
    {{ local_obj.field }}
    {{ external.attribute }}
    """
    accesses = extract_var_accesses(template)

    assert "source" in accesses
    assert "data" in accesses["source"]
    assert "external" in accesses
    assert "attribute" in accesses["external"]
    assert "local_obj" not in accesses
