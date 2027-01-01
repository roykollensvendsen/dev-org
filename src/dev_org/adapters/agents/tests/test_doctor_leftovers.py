"""What doctor's leftovers row says, ending by ending (issue #2684).

The row tells whether dev-org left branches or working copies behind without
a delivery. These tests pin its state, text and fix for each ending, alone
and with an old working copy lying outside dev-org's folders.
"""

from __future__ import annotations

import ast
import json
import pathlib
import shutil
import subprocess
from dataclasses import dataclass

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.commands.doctor import checks
from dev_org.entries.commands.doctor.checks import _check_leftovers

CHECKS = (
    pathlib.Path(__file__).resolve().parents[5]
    / "src"
    / "dev_org"
    / "entries"
    / "commands"
    / "doctor"
    / "checks.py"
)
OLD_COPY = "1 delivery working copy still lies elsewhere"
NOTHING = "nothing dev-org made is left without a delivery"
UNCHECKED = "the leftovers could not be checked: "
FIX = "deliver them or remove the branches"
TWO_BRANCHES = "* devorg-one\n  devorg-two\n\n"
SEVEN_BRANCHES = "".join(f"  devorg-{number}\n" for number in range(1, 8))


def _heads(*names: str) -> str:
    """GitHub's answer when these branches have a pull request."""
    return json.dumps([{"headRefName": name} for name in names])


@dataclass(frozen=True)
class _Case:
    """What git and GitHub answer, and the row doctor must show."""

    row: checks.Row
    branches: str | None = TWO_BRANCHES
    pulls: str | None = "[]"
    pulls_code: int = 0
    old_copy: str | None = None
    missing_tool: str | None = None


def _note(found: str) -> checks.Row:
    return checks.Row("leftovers", "note", found)


def _missing(found: str) -> checks.Row:
    return checks.Row("leftovers", "MISSING", found, fix=FIX)


NOTHING_LEFT = checks.Row("leftovers", "ok", NOTHING)
BOTH_STRAY = "2 delivery branches have no pull request: devorg-one, devorg-two"
BOTH_DELIVERED = _heads("devorg-one", "devorg-two", "other")

CASES = {
    "no branches": _Case(NOTHING_LEFT, branches=""),
    "git is missing": _Case(NOTHING_LEFT, missing_tool="git"),
    "git did not run": _Case(NOTHING_LEFT, branches=None),
    "old working copy only": _Case(_note(OLD_COPY), branches="", old_copy=OLD_COPY),
    "gh is missing": _Case(_note(f"{UNCHECKED}gh is not installed"), missing_tool="gh"),
    "gh is missing, old copy": _Case(
        _note(f"{UNCHECKED}gh is not installed; {OLD_COPY}"), missing_tool="gh", old_copy=OLD_COPY
    ),
    "gh did not run": _Case(_note(f"{UNCHECKED}GitHub did not answer"), pulls=None),
    "GitHub refused": _Case(_note(f"{UNCHECKED}GitHub did not answer"), pulls_code=1),
    "GitHub refused, old copy": _Case(
        _note(f"{UNCHECKED}GitHub did not answer; {OLD_COPY}"), pulls_code=1, old_copy=OLD_COPY
    ),
    "not JSON": _Case(_note(f"{UNCHECKED}the answer is not JSON"), pulls="<html>"),
    "not JSON, old copy": _Case(
        _note(f"{UNCHECKED}the answer is not JSON; {OLD_COPY}"), pulls="<html>", old_copy=OLD_COPY
    ),
    "stray branches": _Case(_missing(BOTH_STRAY)),
    "stray branches, old copy": _Case(_missing(f"{BOTH_STRAY}; {OLD_COPY}"), old_copy=OLD_COPY),
    "one stray branch": _Case(
        _missing("1 delivery branches have no pull request: devorg-two"), pulls=_heads("devorg-one")
    ),
    "more stray branches than shown": _Case(
        _missing(
            "7 delivery branches have no pull request: devorg-1, devorg-2, devorg-3, devorg-4, devorg-5…"
        ),
        branches=SEVEN_BRANCHES,
    ),
    "every branch has a pull request": _Case(NOTHING_LEFT, pulls=BOTH_DELIVERED),
    "every branch has a pull request, old copy": _Case(
        _note(OLD_COPY), pulls=BOTH_DELIVERED, old_copy=OLD_COPY
    ),
}


def _hold_machine(monkeypatch: pytest.MonkeyPatch, workspace: pathlib.Path, case: _Case) -> None:
    """Let the check see only what the case says git, gh and the old folder hold."""

    def run(args: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess[str] | None:
        del timeout
        answer, code = (case.branches, 0) if args[0] == "git" else (case.pulls, case.pulls_code)
        return None if answer is None else subprocess.CompletedProcess(args, code, answer, "")

    monkeypatch.setattr(checks, "DEFAULT_WORKSPACE", workspace)
    monkeypatch.setattr(checks, "_run", run)
    monkeypatch.setattr(checks, "_legacy_working_copy_note", lambda: case.old_copy)
    monkeypatch.setattr(shutil, "which", lambda name: None if name == case.missing_tool else name)


@pytest.mark.parametrize("name", CASES)
def test_the_leftovers_row_for_each_ending(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Each ending keeps its state, its text and its fix."""
    case = CASES[name]
    _hold_machine(monkeypatch, tmp_path, case)
    assert _check_leftovers() == case.row


def test_no_workspace_means_nothing_is_left(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """Before the first delivery there is no checkout to list branches in."""
    _hold_machine(monkeypatch, tmp_path / "absent", CASES["stray branches"])
    assert _check_leftovers() == NOTHING_LEFT


def test_no_doctor_check_is_over_complexity_ten() -> None:
    """Every function in the checks stays small enough to read and test alone."""
    tree = ast.parse(CHECKS.read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    measured = {node.name: complexity(node) for node in functions}
    assert "_check_leftovers" in measured
    assert {name: value for name, value in measured.items() if value > 10} == {}
