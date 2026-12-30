"""Every hook runs on PYTHON_FLOOR, the oldest Python the hooks support.

/usr/bin/python3 on macOS is Python 3.9, and every wiring picks the first
Python that is at least PYTHON_FLOOR of tools/plugin_model.py. The grammar
check parses each hook with ast's feature_version set to the floor, which
refuses syntax a newer Python added, such as a match statement. It does not
see a newer runtime feature, so the second check refuses the ones the hooks
are known to reach for: a union written with | in an annotation, which Python
3.9 evaluates unless the file imports annotations from __future__, a union in
isinstance or issubclass, zip with strict, a dataclass with slots or
kw_only, and a module added after the floor imported outside a try. The suites
prove the rest by starting the hooks with the interpreter HOOK_PYTHON names,
which CI and the container runs point at the floor.
"""

import ast
from pathlib import Path

import pytest

import plugin_model
from tests.conftest import HOOKS_DIR

HOOK_FILES = sorted(path for path in HOOKS_DIR.rglob("*.py") if "__pycache__" not in path.parts)
# Standard modules added after Python 3.9, by the version that added them.
NEWER_MODULES = {"tomllib": (3, 11)}
NEWER_KEYWORDS = {"zip": {"strict"}, "dataclass": {"slots", "kw_only"}}


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _has_union(node: ast.AST | None) -> bool:
    return node is not None and any(isinstance(child, ast.BinOp) and isinstance(child.op, ast.BitOr) for child in ast.walk(node))


def _annotations(tree: ast.AST) -> list[ast.AST]:
    found: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args
            every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
            found += [argument.annotation for argument in every if argument is not None and argument.annotation is not None]
            if node.returns is not None:
                found.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            found.append(node.annotation)
    return found


def _guarded_imports(tree: ast.AST) -> set[int]:
    """The line of every import that sits in the body of a try with a handler."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and node.handlers:
            for statement in node.body:
                lines |= {child.lineno for child in ast.walk(statement) if isinstance(child, (ast.Import, ast.ImportFrom))}
    return lines


def newer_runtime_features(source: str) -> list[str]:
    """Every use in `source` of a runtime feature newer than the floor, as 'line: what'."""
    tree = ast.parse(source)
    future = any(isinstance(node, ast.ImportFrom) and node.module == "__future__" and any(alias.name == "annotations" for alias in node.names) for node in tree.body)
    problems = [] if future else [f"{node.lineno}: a | union in an annotation without the __future__ import" for node in _annotations(tree) if _has_union(node)]
    guarded = _guarded_imports(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            called = _name(node.func)
            if called in ("isinstance", "issubclass") and len(node.args) == 2 and _has_union(node.args[1]):
                problems.append(f"{node.lineno}: a | union in {called}")
            for keyword in node.keywords:
                if keyword.arg in NEWER_KEYWORDS.get(called, set()):
                    problems.append(f"{node.lineno}: {called}({keyword.arg}=)")
        elif isinstance(node, (ast.Import, ast.ImportFrom)) and node.lineno not in guarded:
            modules = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for module in modules:
                added = NEWER_MODULES.get(module.split(".", 1)[0])
                if added and added > plugin_model.PYTHON_FLOOR:
                    problems.append(f"{node.lineno}: import {module} outside a try")
    return problems


@pytest.mark.parametrize("hook", HOOK_FILES, ids=[path.relative_to(HOOKS_DIR).as_posix() for path in HOOK_FILES])
def test_every_hook_parses_with_the_grammar_of_the_floor(hook: Path):
    ast.parse(hook.read_text(encoding="utf-8"), filename=str(hook), feature_version=plugin_model.PYTHON_FLOOR)


@pytest.mark.parametrize("hook", HOOK_FILES, ids=[path.relative_to(HOOKS_DIR).as_posix() for path in HOOK_FILES])
def test_every_hook_uses_no_runtime_feature_newer_than_the_floor(hook: Path):
    assert newer_runtime_features(hook.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("def f(x: int | None) -> None:\n    pass\n", "1: a | union in an annotation without the __future__ import", id="union-annotation"),
        pytest.param("isinstance(1, int | str)\n", "1: a | union in isinstance", id="union-isinstance"),
        pytest.param("zip([], [], strict=False)\n", "1: zip(strict=)", id="zip-strict"),
        pytest.param("import tomllib\n", "1: import tomllib outside a try", id="tomllib"),
    ],
)
def test_the_runtime_check_refuses_each_newer_feature(source: str, expected: str):
    assert newer_runtime_features(source) == [expected]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("from __future__ import annotations\n\ndef f(x: int | None) -> None:\n    pass\n", id="union-with-future"),
        pytest.param("try:\n    import tomllib\nexcept ImportError:\n    tomllib = None\n", id="guarded-import"),
        pytest.param("zip([], [])\n", id="plain-zip"),
    ],
)
def test_the_runtime_check_lets_the_floor_safe_form_through(source: str):
    assert newer_runtime_features(source) == []
