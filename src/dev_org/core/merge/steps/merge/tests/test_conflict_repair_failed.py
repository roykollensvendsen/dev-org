"""A conflict repair that gives up on an error says why in the trace (issue #4356).

On 25.12 the diagram script failed in the repair's clone four times, and the
trace held only the hand-back to the engine, so the cause took a trial in a
fresh clone to find (issue #4353).
"""

from __future__ import annotations

from dev_org.adapters.gateway.github.conflicts import GitHubConflictsMixin
from dev_org.core.merge.steps.merge.conflict_resolve import ENGINE_STEP, hand_on

PR = "4321"
CAUSE = "fatal: could not read from remote repository " + "x" * 400 + " the end"


class _FailingGit(GitHubConflictsMixin):
    """A repair whose git runner refuses every command, with a PR that is open."""

    def __init__(self) -> None:
        self.returned: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": int(PR), "branch": "issue-4321-work"}]

    def _authed_remote(self) -> str:
        return "https://github.com/owner/repo.git"

    def _run_git(self, *args: str) -> str:  # type: ignore[override]
        del args
        raise RuntimeError(CAUSE)

    def conflict_hunks(self, *, pr: str) -> list[str]:
        del pr
        return ["tests/test_a.py"]

    def return_to_engine(self, *, pr: str, hunks: tuple[str, ...]) -> bool:
        del hunks
        self.returned.append(pr)
        return True


def test_a_failed_repair_records_its_step_and_reason_before_the_hand_back() -> None:
    gateway = _FailingGit()
    events: list[tuple[str, dict[str, object]]] = []

    step = hand_on(gateway, PR, lambda kind, data, _message: events.append((kind, data)))  # type: ignore[arg-type]

    assert step == ENGINE_STEP
    kinds = [kind for kind, _ in events]
    assert kinds == ["merge.conflict_repair_failed", "merge.conflict_returned"]
    failed = events[0][1]
    assert failed["pr"] == PR
    assert failed["step"] == "clone"
    assert failed["reason"] == CAUSE[-300:]
    assert str(failed["reason"]).endswith(" the end")
