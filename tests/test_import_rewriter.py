import ast

from unsible.ansible_compat.compat_imports import AnsibleImportRewriter


def test_rewrite_import_from():
    source = "from ansible.plugins.lookup import LookupBase"
    tree = ast.parse(source)

    rewriter = AnsibleImportRewriter()
    tree = rewriter.visit(tree)

    import_node = tree.body[0]
    assert isinstance(import_node, ast.ImportFrom)
    assert import_node.module == "unsible.ansible_compat.plugins.lookup"


def test_rewrite_import():
    source = "import ansible.errors"
    tree = ast.parse(source)

    rewriter = AnsibleImportRewriter()
    tree = rewriter.visit(tree)

    import_node = tree.body[0]
    assert isinstance(import_node, ast.Import)
    assert import_node.names[0].name == "unsible.ansible_compat.errors"


def test_rewrite_nested_ansible_import():
    source = "from ansible.utils.display import Display"
    tree = ast.parse(source)

    rewriter = AnsibleImportRewriter()
    tree = rewriter.visit(tree)

    import_node = tree.body[0]
    assert isinstance(import_node, ast.ImportFrom)
    assert import_node.module == "unsible.ansible_compat.utils.display"


def test_non_ansible_imports_unchanged():
    source = "from pathlib import Path"
    tree = ast.parse(source)

    original = ast.unparse(tree)
    rewriter = AnsibleImportRewriter()
    tree = rewriter.visit(tree)
    rewritten = ast.unparse(tree)

    assert original == rewritten


def test_multiple_imports():
    source = """
from ansible.plugins.lookup import LookupBase
from ansible.errors import AnsibleError
import os
"""
    tree = ast.parse(source)

    rewriter = AnsibleImportRewriter()
    tree = rewriter.visit(tree)

    assert tree.body[0].module == "unsible.ansible_compat.plugins.lookup"
    assert tree.body[1].module == "unsible.ansible_compat.errors"
    assert isinstance(tree.body[2], ast.Import)
    assert tree.body[2].names[0].name == "os"
