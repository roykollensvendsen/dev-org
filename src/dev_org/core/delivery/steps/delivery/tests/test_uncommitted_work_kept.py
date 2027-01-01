"""Uncommitted work is never erased, and never blocks its issue (DEL-R37, issue #5894).

The rule had no test of its own: a later change could delete a working copy
that still holds an engine's uncommitted change, or leave the issue held by
it, and no check would say so. These tests run the runner's own ``deliver``
on a real git copy with a remote, with the scripted engine that finishes the
change but never commits it. Only the board is a stand-in.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.test_scenario_uncommitted import ISSUE, _case, _hold_solution

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.claim import CLAIMED_REASON
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _Gateway, _repo
from dev_org.model.board.board_files import expected_files
from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Attempt, Task

#: The rule every failure here names, so a reader knows what was broken.
RULE = "DEL-R37"


class _Board(_Gateway):
    """The gateway double, reading the practice issue whose engine leaves its change uncommitted."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The practice issue's title and body."""
        return super().read_issue(external_id) | {"title": _case().title, "body": _case().body}


class _LookingEngine(ScriptedEngine):
    """The next attempt's engine: it notes where it started and what it found, and adds nothing."""

    def __init__(self) -> None:
        """Start having seen no working copy."""
        super().__init__()
        self.seen: dict[str, bool] = {}
        self.workspace = ""

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Record the working copy and which expected files it holds, then end without a change."""
        del task, attempt, mandate, budget
        self.workspace = workspace
        self.seen = {
            path: (pathlib.Path(workspace) / path).is_file() for path in sorted(expected_files(_case().body))
        }
        msg = "the looking engine adds nothing"
        raise EngineError(msg)


class _DiscardingRunner(DeliveryRunner):
    """A runner whose clean-up was changed to discard the attempt's working copy, as AC3 imagines."""

    def deliver(
        self, *, external_id: str, attempt_id: str | None = None, attempt_number: int | None = None
    ) -> dict[str, object]:
        """Deliver, then throw the working copy away."""
        result = super().deliver(
            external_id=external_id, attempt_id=attempt_id, attempt_number=attempt_number
        )
        if self.worktrees_root is not None:
            shutil.rmtree(self.worktrees_root / str(result["branch"]))
        return result


def _git(where: pathlib.Path, *args: str) -> tuple[int, str]:
    """Run git in ``where``; return its exit code and output."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    return done.returncode, done.stdout.strip()


def _runner(
    tmp_path: pathlib.Path, engine: ScriptedEngine, kind: type[DeliveryRunner] = DeliveryRunner
) -> DeliveryRunner:
    """A runner on the test copy, with its own worktrees, scratch and claims under ``tmp_path``."""
    runner = kind(
        workspace=tmp_path / "work",
        gateway=cast("Any", _Board()),
        engine=cast("Any", engine),
        engine_budget_s=60,
        verify_commands=("true",),
        worktrees_root=tmp_path / "trees",
        scratch_root=tmp_path / "scratch",
    )
    runner.claims_root = tmp_path / "claims"
    return runner


def _project(tmp_path: pathlib.Path) -> pathlib.Path:
    """The test copy with a bare origin and the practice issue's prepared change."""
    work = _repo(tmp_path)
    _hold_solution(work)
    return work


def _kept_in_history(origin: pathlib.Path, branch: str, path: str) -> bool:
    """Whether ``path`` is committed on the pushed branch or under a ``partial/`` tag on the hub."""
    _, tags = _git(origin, "tag", "--list", "partial/*")
    refs = [f"refs/heads/{branch}", *tags.split()]
    return any(_git(origin, "cat-file", "-e", f"{ref}:{path}")[0] == 0 for ref in refs)


def _lost_paths(tmp_path: pathlib.Path, branch: str) -> list[str]:
    """The expected files missing from the working copy, or committed nowhere the hub keeps."""
    tree = tmp_path / "trees" / branch
    origin = tmp_path / "origin.git"
    paths = sorted(expected_files(_case().body))
    return [
        path for path in paths if not (tree / path).is_file() or not _kept_in_history(origin, branch, path)
    ]


def assert_work_kept(tmp_path: pathlib.Path, branch: str) -> None:
    """Fail naming DEL-R37 and every path whose uncommitted work an attempt's end lost."""
    lost = _lost_paths(tmp_path, branch)
    assert not lost, f"{RULE}: the attempt's uncommitted work was lost: {', '.join(lost)}"


def test_uncommitted_work_is_committed_and_its_working_copy_stays(tmp_path: pathlib.Path) -> None:
    """AC1: after the attempt, every changed file is in its working copy and committed on the hub."""
    _project(tmp_path)

    result = _runner(tmp_path, ScriptedEngine()).deliver(external_id=ISSUE)

    branch = str(result["branch"])
    assert_work_kept(tmp_path, branch)
    _, status = _git(tmp_path / "trees" / branch, "status", "--porcelain")
    assert status == "", f"{RULE}: work was left only uncommitted: {status}"


def test_the_kept_work_frees_its_issue_for_the_next_attempt(tmp_path: pathlib.Path) -> None:
    """AC2: no claim holds the issue, and the next attempt starts in the same copy with the work in it."""
    _project(tmp_path)
    result = _runner(tmp_path, ScriptedEngine()).deliver(external_id=ISSUE)
    branch = str(result["branch"])
    assert attempt_claim.live_holder(tmp_path / "claims", ISSUE) is None

    looking = _LookingEngine()
    with pytest.raises(DeliveryError) as ended:
        _runner(tmp_path, looking).deliver(external_id=ISSUE)

    assert ended.value.reason != CLAIMED_REASON
    assert pathlib.Path(looking.workspace) == tmp_path / "trees" / branch
    assert looking.seen == dict.fromkeys(sorted(expected_files(_case().body)), True)
    assert attempt_claim.live_holder(tmp_path / "claims", ISSUE) is None
    assert_work_kept(tmp_path, branch)


def test_a_clean_up_that_discards_the_working_copy_fails_by_rule_and_path(tmp_path: pathlib.Path) -> None:
    """AC3: a clean-up changed to discard the working copy makes the check name DEL-R37 and the path."""
    _project(tmp_path)

    result = _runner(tmp_path, ScriptedEngine(), _DiscardingRunner).deliver(external_id=ISSUE)

    with pytest.raises(AssertionError, match=r"DEL-R37: .*lost: parity\.py, tests/test_parity\.py"):
        assert_work_kept(tmp_path, str(result["branch"]))
