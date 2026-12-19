"""A PR red only because the main it ran on was red is updated, not handed back (issue #1816)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.ready_on_ci_round import WaitingDrafts
from dev_org.core.red_from_main import RED_FROM_MAIN_EVENT, RedFromMain
from dev_org.core.red_pr_sweep import SWEPT_EVENT, RedPrSweep
from dev_org.gateway.github_ci_handback import red_evidence_on, update_branch_on

if TYPE_CHECKING:
    from pathlib import Path

RED_BASE = "e4fb6fe1" + "0" * 32
MAIN_TESTS = [f"tests/test_folders.py::test_reads_operator_folder_{n}" for n in range(13)]


class FakeGitHub:
    """PR #1800 on the red main e4fb6fe1, failing main's 13 tests; main is green again."""

    def __init__(self, pr_tests: list[str]) -> None:
        self.pr_tests = pr_tests
        self.updated: list[str] = []

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        log = "\n".join(f"FAILED {test} - AssertionError" for test in self.pr_tests)
        return [{"name": "test", "head_sha": f"head-of-{pr}", "log": log}]

    def pr_base_commit(self, *, pr: str) -> str:
        return RED_BASE if pr == "1800" else ""

    def main_failed_tests_on(self, sha: str) -> list[str]:
        return list(MAIN_TESTS) if sha == RED_BASE else []

    def rebase_pr(self, *, pr: str) -> bool:
        self.updated.append(pr)
        return True


def _sweep(
    github: FakeGitHub, events: list[tuple[str, dict[str, object]]], tmp_path: Path
) -> tuple[RedPrSweep, WaitingDrafts]:
    register = WaitingDrafts(tmp_path / "waiting.json")

    def emit(event: str, payload: dict[str, object]) -> None:
        events.append((event, payload))

    from_main = RedFromMain(red_evidence_on(lambda: github), update_branch_on(lambda: github), emit)
    sweep = RedPrSweep(lambda: [("1789", "1800")], emit, register=register, from_main=from_main)
    return sweep, register


def test_pr_red_with_mains_failures_is_updated_not_handed_back(tmp_path: Path) -> None:
    github = FakeGitHub(MAIN_TESTS)
    events: list[tuple[str, dict[str, object]]] = []
    sweep, register = _sweep(github, events, tmp_path)

    assert sweep() == []
    assert github.updated == ["1800"]
    assert "1789" not in register.handback_issues()
    kinds = [event for event, _ in events]
    assert RED_FROM_MAIN_EVENT in kinds
    assert SWEPT_EVENT not in kinds
    payload = dict(events)[RED_FROM_MAIN_EVENT]
    assert payload["base_sha"] == RED_BASE
    assert payload["tests"] == MAIN_TESTS


def test_pr_with_its_own_failure_is_still_handed_back(tmp_path: Path) -> None:
    github = FakeGitHub([*MAIN_TESTS, "tests/test_new.py::test_own_bug"])
    events: list[tuple[str, dict[str, object]]] = []
    sweep, register = _sweep(github, events, tmp_path)

    assert sweep() == [("1789", "1800")]
    assert github.updated == []
    assert "1789" in register.handback_issues()
    assert [event for event, _ in events] == [SWEPT_EVENT]


def test_pr_whose_update_conflicts_is_handed_back(tmp_path: Path) -> None:
    github = FakeGitHub(MAIN_TESTS)
    github.rebase_pr = lambda *, pr: pr == "conflict-free"  # type: ignore[method-assign]
    events: list[tuple[str, dict[str, object]]] = []
    sweep, _ = _sweep(github, events, tmp_path)

    assert sweep() == [("1789", "1800")]
    assert RED_FROM_MAIN_EVENT not in [event for event, _ in events]
