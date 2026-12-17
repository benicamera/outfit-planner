"""The hexagonal dependency rule, enforced on imports."""

import ast
import sys
from pathlib import Path

PACKAGE = Path(__file__).parent.parent / "src" / "outfit_planner"


def _imports(layer: str) -> set[tuple[str, str]]:
    found = set()
    for path in (PACKAGE / layer).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                found |= {(path.name, alias.name) for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                found.add((path.name, node.module))
    return found


def _allowed(module: str, prefixes: tuple[str, ...]) -> bool:
    top = module.split(".")[0]
    return top in sys.stdlib_module_names or module.startswith(prefixes)


def test_domain_depends_only_on_the_standard_library_and_itself():
    bad = {m for m in _imports("domain") if not _allowed(m[1], ("outfit_planner.domain",))}
    assert not bad


def test_application_depends_only_on_domain_and_itself():
    prefixes = ("outfit_planner.domain", "outfit_planner.application")
    bad = {m for m in _imports("application") if not _allowed(m[1], prefixes)}
    assert not bad
