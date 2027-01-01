"""A leftover folder never blocks a delivery's workspace (issue #1210).

A folder at the workspace path holding only ``.devorg/report.json`` made
``git worktree add`` refuse every later attempt. These tests show the folder
moved aside and the worktree then made, a folder another live attempt holds
left alone, and a report for a missing workspace kept in the attempt's record
instead of recreating the folder.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.agents.report_place import ReportPlace
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.workspace import workspace_prepare
from dev_org.foundation.state.models import Attempt

if TYPE_CHECKING:
    import pathlib


def _git(cwd: pathlib.Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(
        repo,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.com",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )
    return repo


def _leftover(path: pathlib.Path) -> pathlib.Path:
    (path / ".devorg").mkdir(parents=True)
    (path / ".devorg" / "report.json").write_text('{"intent": "old"}', encoding="utf-8")
    return path


def test_a_folder_holding_only_a_report_is_moved_aside_and_the_attempt_goes_on(
    tmp_path: pathlib.Path,
) -> None:
    repo = _repo(tmp_path)
    worktree = _leftover(tmp_path / "work" / "1210-leftover")
    state = tmp_path / "state"
    events: list[dict[str, object]] = []
    owner = Attempt(id="a-mine", task_id="t-GH-1210")
    kept = workspace_prepare.clear_leftover(
        worktree, state_root=state, claims_root=tmp_path / "claims", owner=owner, emit=events.append
    )
    assert kept is not None
    assert kept.parent.parent == state / "keep"
    assert json.loads((kept / ".devorg" / "report.json").read_text(encoding="utf-8")) == {"intent": "old"}
    assert not worktree.exists()
    assert events == [
        {
            "event": workspace_prepare.MOVED_EVENT,
            "task_id": "t-GH-1210",
            "attempt_id": owner.id,
            "issue": "GH-1210",
            "from": str(worktree),
            "to": str(kept),
        }
    ]
    _git(repo, "worktree", "add", "-q", "-b", "1210-leftover", str(worktree), "main")
    assert workspace_prepare.is_worktree(worktree)


def test_a_folder_a_live_attempt_holds_is_left_alone(tmp_path: pathlib.Path) -> None:
    worktree = _leftover(tmp_path / "work" / "1210-leftover")
    claims = tmp_path / "claims"
    events: list[dict[str, object]] = []
    attempt_claim.take(claims, external_id="GH-1210", attempt_id="a-other")  # this live process holds it
    kept = workspace_prepare.clear_leftover(
        worktree,
        state_root=tmp_path / "state",
        claims_root=claims,
        owner=Attempt(id="a-mine", task_id="t-GH-1210"),
        emit=events.append,
    )
    assert kept is None
    assert (worktree / ".devorg" / "report.json").is_file()
    assert events == []
    assert not (tmp_path / "state").exists()


def test_a_real_worktree_is_never_moved(tmp_path: pathlib.Path) -> None:
    repo = _repo(tmp_path)
    worktree = tmp_path / "work" / "1210-leftover"
    _git(repo, "worktree", "add", "-q", "-b", "1210-leftover", str(worktree), "main")
    kept = workspace_prepare.clear_leftover(
        worktree, state_root=tmp_path / "state", claims_root=tmp_path / "claims", owner=None, emit=print
    )
    assert kept is None
    assert workspace_prepare.is_worktree(worktree)


def test_a_report_for_a_missing_workspace_is_written_to_the_record(tmp_path: pathlib.Path) -> None:
    workspace, record = tmp_path / "work" / "1210-leftover", tmp_path / "attempts" / "a-1"
    place = ReportPlace(workspace, record)
    report = json.dumps({"schema": "dev-org.engine-report.v1", "intent": "x"})
    verdict = place.decide(
        "Write", {"file_path": str(workspace / ".devorg" / "report.json"), "content": report}
    )
    assert verdict is not None
    assert str(record / "report.json") in verdict.message
    assert (record / "report.json").read_text(encoding="utf-8") == report
    assert not workspace.exists()


def test_a_report_in_a_live_worktree_is_written_there(tmp_path: pathlib.Path) -> None:
    workspace = tmp_path / "ws"
    (workspace / ".git").mkdir(parents=True)
    place = ReportPlace(workspace, tmp_path / "attempts" / "a-1")
    target = {"file_path": str(workspace / ".devorg" / "report.json"), "content": "{}"}
    assert place.decide("Write", target) is None
    assert place.decide("Write", {"file_path": str(tmp_path / "other.txt"), "content": ""}) is None
    assert not (tmp_path / "attempts").exists()
