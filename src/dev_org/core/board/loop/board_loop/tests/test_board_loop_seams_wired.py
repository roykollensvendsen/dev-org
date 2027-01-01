"""Every optional seam of the board loop is passed by code that builds it (issue #4808).

On 26.12 the loop stood at its open pull request limit with red pull
requests and no lane working: the ``stuck_prs`` seam existed, but no
command passed it, so the mend never ran.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.board.loop.board_loop import stuck_from
from dev_org.core.board.loop.board_loop.loop import BoardLoop
from dev_org.core.board.loop.board_loop.open_pr_limit import BEHIND_IN_CONFLICT, RED_CHECK, StuckPr
from dev_org.service.board import stuck_pr_wiring

SRC = pathlib.Path(__file__).resolve().parents[7] / "src"

#: Seams meant to stay off in every builder, each with its reason. None is today.
MEANT_OFF: dict[str, str] = {}


def _optional_callable_seams() -> set[str]:
    """The ``BoardLoop`` fields typed as an optional callable that default to None."""
    notes = {
        name: str(note)
        for cls in BoardLoop.__mro__
        for name, note in vars(cls).get("__annotations__", {}).items()
    }
    return {
        name for name, note in notes.items() if "Callable" in note and getattr(BoardLoop, name, 0) is None
    }


def _is_loop_call(node: ast.AST) -> bool:
    """Whether a node is a call of ``BoardLoop(...)``, plain or through a module."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    return getattr(func, "id", None) == "BoardLoop" or getattr(func, "attr", None) == "BoardLoop"


def _set_on_loop(node: ast.AST) -> set[str]:
    """The attribute names an assignment like ``loop.disk_low = ...`` sets."""
    if not isinstance(node, ast.Assign):
        return set()
    return {target.attr for target in node.targets if isinstance(target, ast.Attribute)}


def _passed_seams() -> set[str]:
    """Every keyword a ``BoardLoop(...)`` call under ``src/`` passes, and every attribute set later."""
    passed: set[str] = set()
    builders = [path for path in SRC.rglob("*.py") if "board_loop" not in path.parts]
    for path in builders:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            passed |= _set_on_loop(node)
            if _is_loop_call(node):
                passed |= {kw.arg for kw in node.keywords if kw.arg}  # type: ignore[attr-defined]
    return passed


def test_every_optional_seam_is_passed_or_named_as_meant_off() -> None:
    unwired = _optional_callable_seams() - _passed_seams() - set(MEANT_OFF)
    assert not unwired, f"BoardLoop seams no builder passes: {sorted(unwired)}"


def test_the_meant_off_list_names_only_seams_that_are_off() -> None:
    stale = set(MEANT_OFF) & _passed_seams()
    assert not stale, f"named as meant off but passed: {sorted(stale)}"


def test_stuck_prs_is_passed_by_the_builders() -> None:
    assert "stuck_prs" in _passed_seams()


def _pr(number: int, **facts: object) -> dict[str, object]:
    base: dict[str, object] = {"number": number, "isDraft": False, "body": f"Closes #{number + 1000}"}
    return {**base, "createdAt": f"2026-12-{number:02d}T00:00:00Z", **facts}


def test_the_reader_names_red_and_conflicting_pull_requests_with_their_issue() -> None:
    prs = [
        _pr(1, statusCheckRollup=[{"conclusion": "FAILURE"}]),
        _pr(2, mergeable="CONFLICTING", statusCheckRollup=[{"conclusion": "SUCCESS"}]),
        _pr(3, statusCheckRollup=[{"conclusion": "SUCCESS"}]),
        _pr(4, isDraft=True, statusCheckRollup=[{"conclusion": "FAILURE"}]),
        _pr(5, body="no closing line", statusCheckRollup=[{"conclusion": "FAILURE"}]),
    ]
    stuck = stuck_pr_wiring.reader("o/r", stuck_from, read=lambda _repo: prs)()
    assert stuck == [
        StuckPr("1001", "1", RED_CHECK, "2026-12-01T00:00:00Z"),
        StuckPr("1002", "2", BEHIND_IN_CONFLICT, "2026-12-02T00:00:00Z"),
    ]


def test_an_unreadable_github_means_nothing_is_stuck() -> None:
    def broken(_repo: str) -> list[dict[str, object]]:
        raise OSError

    assert stuck_pr_wiring.reader("o/r", stuck_from, read=broken)() == []
