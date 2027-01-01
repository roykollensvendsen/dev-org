"""The conflict send-back carries the real hunks (issue #1498).

On 18 Dec PR #1187 was sent back twice with an empty hunk list, and PR #1491
was never sent back at all. These tests build a small recorded repository
with one conflicting file and check the hunks, and the merge pass's hand-off.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github_sent_back import ConflictReturnMixin
from dev_org.core.merge.steps.merge import MergePolicy, MergeService
from dev_org.core.merge.steps.merge.conflict_resolve import ENGINE_STEP, NO_HUNKS, hand_on
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr, _RefusingRebaseGateway

if TYPE_CHECKING:
    from pathlib import Path


def _git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


def _recorded_origin(tmp_path: Path) -> str:
    """A bare origin whose branch ``devorg/7-x`` conflicts with main in one file."""
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@t")
    _git(work, "config", "user.name", "t")
    (work / "stats.py").write_text("a = 1\nb = 2\nc = 3\n")
    (work / "other.py").write_text("x = 1\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "base")
    _git(work, "checkout", "-qb", "devorg/7-x")
    (work / "stats.py").write_text("a = 1\nb = 20\nc = 3\n")
    _git(work, "commit", "-qam", "branch")
    _git(work, "checkout", "-q", "main")
    (work / "stats.py").write_text("a = 1\nb = 200\nc = 3\n")
    _git(work, "commit", "-qam", "main")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(origin)], check=True)
    return str(origin)


class _Adapter(ConflictReturnMixin):
    def __init__(self, remote: str) -> None:
        self.remote = remote

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": 7, "branch": "devorg/7-x", "head_sha": "abc", "labels": []}]

    def _authed_remote(self) -> str:
        return self.remote


def test_conflict_hunks_returns_the_real_hunks_of_a_recorded_repository(tmp_path: Path) -> None:
    hunks = _Adapter(_recorded_origin(tmp_path)).conflict_hunks(pr="7")

    assert hunks == ["stats.py:2-6"]


class _TwoConflicts(_RefusingRebaseGateway):
    def __init__(self, *, hunks: list[str]) -> None:
        dirty = {"state": "dirty", "failed_checks": []}
        super().__init__({"1": dict(dirty), "2": dict(dirty)}, refused=set())
        self.hunks = hunks
        self.returned: list[str] = []

    def resolve_conflict(self, *, pr: str) -> bool:
        del pr
        return False

    def conflict_hunks(self, *, pr: str) -> list[str]:
        del pr
        return list(self.hunks)

    def return_to_engine(self, *, pr: str, hunks: tuple[str, ...]) -> bool:
        del hunks
        self.returned.append(pr)
        return True


def _service(gateway: _TwoConflicts) -> tuple[MergeService, list[tuple[str, dict[str, object]]]]:
    events: list[tuple[str, dict[str, object]]] = []
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    return service, events


def test_every_conflicted_pr_is_sent_back_once_per_main_head() -> None:
    gateway = _TwoConflicts(hunks=["stats.py:2-6"])
    service, events = _service(gateway)

    service.run_once([_pr(number="1"), _pr(number="2")])
    service.run_once([_pr(number="1"), _pr(number="2")])

    returned = [str(payload["pr"]) for kind, payload in events if kind == "merge.conflict_returned"]
    assert sorted(returned) == ["1", "2"]
    assert sorted(gateway.returned) == ["1", "2"]


def test_a_refused_update_with_no_hunks_still_goes_back_to_its_engine() -> None:
    gateway = _TwoConflicts(hunks=[])
    events: list[tuple[str, dict[str, object]]] = []

    step = hand_on(gateway, "1", lambda kind, payload, _message: events.append((kind, payload)))  # type: ignore[arg-type]

    assert step == ENGINE_STEP
    assert gateway.returned == ["1"]
    assert events == [("merge.conflict_returned", {"pr": "1", "step": "engine", "hunks": [NO_HUNKS]})]
