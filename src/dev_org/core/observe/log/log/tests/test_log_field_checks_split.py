"""The checks of single payload fields stay in a file of their own (issue #3052).

The journal's record shape was almost at the line limit because it also held
the check of every field. These tests read the two files' code, so the checks
cannot drift back and the two files cannot come to need each other.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org.core.observe.log.log import field_checks, schema

ROOT = Path(__file__).resolve().parents[7]
FOLDER = ROOT / "src" / "dev_org" / "core" / "observe" / "log" / "log"
PACKAGE = "dev_org.core.observe.log.log"
SCHEMA_LINE_LIMIT = 650


def _source(name: str) -> str:
    """The code of one file in the journal's folder."""
    return (FOLDER / name).read_text(encoding="utf-8")


def _imported(node: ast.AST) -> list[str]:
    """The full names one import statement may load, relative ones resolved."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    parents = PACKAGE.split(".")
    base = parents[: len(parents) - node.level + 1] if node.level else []
    module = ".".join([*base, *filter(None, [node.module])])
    return [module, *(f"{module}.{alias.name}" for alias in node.names)]


def _imports_schema(source: str) -> bool:
    """Whether code imports the record schema, at the top or inside a function."""
    names = {name for node in ast.walk(ast.parse(source)) for name in _imported(node)}
    return f"{PACKAGE}.schema" in names


def _is_field_check(function: ast.FunctionDef) -> bool:
    """Whether a function is named or shaped as the check of one field."""
    arguments = {argument.arg for argument in function.args.args}
    return function.name.startswith("_check_") or "field_name" in arguments


def _field_checks_in(source: str) -> list[str]:
    """The checks of a single field that code defines."""
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    return [function.name for function in functions if _is_field_check(function)]


def test_the_checks_never_import_the_schema_and_the_schema_defines_none() -> None:
    assert not _imports_schema(_source("field_checks.py"))
    assert _field_checks_in(_source("schema.py")) == []
    assert "_check_field_type" in _field_checks_in(_source("field_checks.py"))


def test_the_checks_and_their_table_have_a_file_the_guide_names() -> None:
    assert "_CHECKS_BY_NAME" in vars(field_checks)
    assert "_CHECKS_BY_NAME" not in vars(schema)
    assert len(_source("schema.py").splitlines()) < SCHEMA_LINE_LIMIT
    assert "- `field_checks.py`: " in _source("AGENTS.md")


def test_a_writer_meets_the_moved_check_and_the_same_error_classes() -> None:
    """The record a writer builds runs the moved check; both import paths give one class."""
    assert schema.InvalidRecordError is field_checks.InvalidRecordError
    assert schema.LogError is field_checks.LogError
    payload = {
        "pr": "21",
        "merge_commit": "a" * 40,
        "by": "dev-org",
        "rule": "green_complete_unprotected",
        "approved_by": None,
    }
    with pytest.raises(schema.InvalidRecordError, match="'pr' must be whole seconds or an integer"):
        schema.make_record("pr.merged", "example/shop", payload, issue=11)


@pytest.mark.parametrize(
    "line",
    [
        "import dev_org.core.observe.log.log.schema",
        "from dev_org.core.observe.log.log import schema",
        "from dev_org.core.observe.log.log.schema import LogRecord",
        "from . import schema",
        "from .schema import LogRecord",
        "def late():\n    from dev_org.core.observe.log.log.schema import LogRecord",
    ],
)
def test_every_way_to_import_the_schema_is_seen(line: str) -> None:
    assert _imports_schema(line)


@pytest.mark.parametrize(
    "line", ["def _check_text(event, name, value): ...", "def text(event_type, field_name, value): ..."]
)
def test_a_field_check_that_came_back_is_seen(line: str) -> None:
    assert len(_field_checks_in(line)) == 1
