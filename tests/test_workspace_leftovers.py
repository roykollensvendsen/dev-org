"""The workspace finds what a past delivery left behind (issue #1807)."""

from __future__ import annotations

import ast
import inspect

from dev_org import service
from dev_org.core.workspace import leftovers


def test_a_branch_with_an_open_pr_is_asked_through_the_callers_gh(monkeypatch):
    """The GitHub call comes from the caller, so the workspace knows no gateway."""
    asked: list[list[str]] = []

    def run_gh(command):
        asked.append(list(command))
        return '[{"number": 7}]'

    monkeypatch.setattr(leftovers.shutil, "which", lambda name: f"/usr/bin/{name}")

    assert leftovers.branch_has_pr("devorg/7-x", repo="o/r", run_gh=run_gh)
    assert asked == [["/usr/bin/gh", "pr", "list", "-R", "o/r", "--head", "devorg/7-x", "--json", "number"]]
    assert not leftovers.branch_has_pr("devorg/8-y", repo="o/r", run_gh=lambda _command: "[]")


def test_the_workspace_imports_no_gateway_or_engine():
    """ADR-DEV-012: the moved code depends on no gateway or agents module."""
    tree = ast.parse(inspect.getsource(leftovers))
    imported = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert not [name for name in imported if ".gateway" in name or ".agents" in name]


def test_the_service_keeps_no_copy_of_the_moved_helpers():
    """The service only calls the workspace; the old helpers are gone from it."""
    for name in ("_delivery_branches", "_worktree_list", "_engine_processes", "_kill_process", "_PROC"):
        assert not hasattr(service, name), name
