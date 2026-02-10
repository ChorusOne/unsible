import ast
import functools
import importlib.util
import sys
from pathlib import Path
from typing import Any


class AnsibleImportRewriter(ast.NodeTransformer):
    def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.ImportFrom:
        if node.module and node.module.startswith("ansible"):
            node.module = node.module.replace("ansible", "unsible.ansible_compat", 1)
        return node

    def visit_Import(self, node: ast.Import) -> ast.Import:
        for alias in node.names:
            if alias.name.startswith("ansible"):
                alias.name = alias.name.replace("ansible", "unsible.ansible_compat", 1)
        return node


@functools.cache
def load_plugin_with_compat(plugin_file: Path, module_name: str) -> Any:
    with open(plugin_file) as f:
        source = f.read()

    tree = ast.parse(source, filename=str(plugin_file))
    tree = AnsibleImportRewriter().visit(tree)
    ast.fix_missing_locations(tree)

    code = compile(tree, str(plugin_file), "exec")

    spec = importlib.util.spec_from_file_location(module_name, plugin_file)
    if not spec:
        return None

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module

    exec(code, module.__dict__)

    return module
