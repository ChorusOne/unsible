from collections.abc import Iterator
from typing import Any

from minijinja import Environment
from minijinja.ast import (
    AutoEscape,
    BinOp,
    Call,
    Const,
    Do,
    EmitExpr,
    EmitRaw,
    Filter,
    FilterBlock,
    ForLoop,
    GetAttr,
    GetItem,
    IfCond,
    IfExpr,
    List,
    Map,
    Set,
    SetBlock,
    Slice,
    Template,
    Test,
    UnaryOp,
    Var,
    WithBlock,
)


class UndefinedError(Exception):
    pass


class AnsibleUndefined:
    __slots__ = ("_undefined_name",)

    def __init__(self, name=""):
        self._undefined_name = name

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return AnsibleUndefined(name=f"{self._undefined_name}.{name}")

    def __getitem__(self, key):
        return AnsibleUndefined(name=f"{self._undefined_name}[{key!r}]")

    def __str__(self):
        raise UndefinedError(f"Attempted to render undefined variable: {self._undefined_name!r}")

    def __repr__(self):
        return f"AnsibleUndefined({self._undefined_name!r})"

    def __bool__(self):
        return False

    def __iter__(self):
        raise UndefinedError(f"Attempted to iterate undefined variable: {self._undefined_name!r}")

    def __len__(self):
        raise UndefinedError(f"Attempted to get length of undefined variable: {self._undefined_name!r}")

    def __eq__(self, other):
        return isinstance(other, AnsibleUndefined)

    def __hash__(self):
        return hash(self._undefined_name)


def iter_child_nodes(node) -> Iterator:
    if isinstance(node, Template):
        yield from node.children
    elif isinstance(node, EmitExpr):
        yield node.expr
    elif isinstance(node, EmitRaw):
        pass
    elif isinstance(node, Set):
        yield node.target
        yield node.expr
    elif isinstance(node, SetBlock):
        yield node.target
        if node.filter is not None:
            yield node.filter
        yield from node.body
    elif isinstance(node, IfCond):
        yield node.expr
        yield from node.true_body
        yield from node.false_body
    elif isinstance(node, ForLoop):
        yield node.target
        yield node.iter
        if node.filter_expr is not None:
            yield node.filter_expr
        yield from node.body
        yield from node.else_body
    elif isinstance(node, WithBlock):
        for pair in node.assignments:
            yield pair[0]
            yield pair[1]
        yield from node.body
    elif isinstance(node, AutoEscape):
        yield node.enabled
        yield from node.body
    elif isinstance(node, FilterBlock):
        yield node.filter
        yield from node.body
    elif isinstance(node, Do):
        yield node.call
    elif isinstance(node, BinOp):
        yield node.left
        yield node.right
    elif isinstance(node, UnaryOp):
        yield node.expr
    elif isinstance(node, GetAttr):
        yield node.expr
    elif isinstance(node, GetItem):
        yield node.expr
        yield node.subscript_expr
    elif isinstance(node, Filter):
        if node.expr is not None:
            yield node.expr
        for arg in node.args:
            yield arg.expr
    elif isinstance(node, Test):
        yield node.expr
        for arg in node.args:
            yield arg.expr
    elif isinstance(node, Call):
        yield node.expr
        for arg in node.args:
            yield arg.expr
    elif isinstance(node, IfExpr):
        yield node.test_expr
        yield node.true_expr
        if node.false_expr is not None:
            yield node.false_expr
    elif isinstance(node, List):
        yield from node.items
    elif isinstance(node, Map):
        yield from node.keys
        yield from node.values
    elif isinstance(node, Slice):
        yield node.expr
        if node.start is not None:
            yield node.start
        if node.stop is not None:
            yield node.stop
        if node.step is not None:
            yield node.step
    elif isinstance(node, Var):
        pass
    elif isinstance(node, Const):
        pass


def find_all(node, node_type) -> Iterator:
    stack = list(iter_child_nodes(node))
    while stack:
        n = stack.pop()
        if isinstance(n, node_type):
            yield n
        stack.extend(iter_child_nodes(n))


def is_const_str_getitem(node) -> bool:
    return (
        isinstance(node, GetItem)
        and isinstance(node.subscript_expr, Const)
        and isinstance(node.subscript_expr.value, str)
    )


def get_expression_source(template_source: str, ast) -> str | None:
    if not isinstance(ast, Template) or len(ast.children) != 1:
        return None
    child = ast.children[0]
    if not isinstance(child, EmitExpr):
        return None
    # The root expression span may include the {{ prefix,
    # so strip delimiters from source directly
    stripped = template_source.strip()
    if stripped.startswith("{{") and stripped.endswith("}}"):
        return stripped[2:-2].strip()
    return None


def make_env() -> Environment:
    env = Environment()
    env.undefined_behavior = "chainable"
    return env


def eval_expression(env: Environment, expression: str, context: Any) -> Any:
    return env.eval_expr_ctx(expression, context)


def render_template_str(env: Environment, source: str, context: Any) -> str:
    return env.render_str_ctx(source, context)
