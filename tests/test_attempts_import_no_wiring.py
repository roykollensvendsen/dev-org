"""The engine run reads the delivery wiring off its seams, never by import (issue #4897)."""

from __future__ import annotations

import ast
import pathlib

from dev_org import service

RUN = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org" / "attempts" / "run.py"
HELPERS = ("delivery_clone_remote", "refuse_delivery", "last_check_time", "refused_exit")


def _imported_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_the_engine_run_does_not_import_the_delivery_wiring() -> None:
    imported = _imported_names(ast.parse(RUN.read_text(encoding="utf-8")))
    assert not [name for name in imported if "delivery_wiring" in name]
    for helper in HELPERS:
        assert callable(getattr(service, helper))
