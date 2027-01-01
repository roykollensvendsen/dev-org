"""Stopping one issue ends only that attempt, and keeps its work (DEL-R45, DEL-R37, issue #5909).

Two scripted deliveries run side by side through the real commands:
``dev-org start --once`` looks at a board folder, a GitHub folder with a bare
remote and an engine script (the GEN-R44 seams), and ``dev-org stop 31``
ends one of them. Only the clock is set by the test. The other delivery must
run on to its pull request, the stopped one must keep its uncommitted file,
and the log must name exactly one end, for the stopped attempt only.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.board_dir import BOARD_DIR_ENV
from dev_org.adapters.gateway.clock import CLOCK_ENV
from dev_org.adapters.gateway.engine_script import SCRIPT_ENV
from dev_org.adapters.gateway.github_dir import GITHUB_DIR_ENV
from dev_org.core.observe.log.log import FileLogStore
from dev_org.entries.commands import status
from dev_org.entries.commands.deliver import deliver_guard
from dev_org.service.delivery import attempt_records, delivery_wiring
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pathlib

#: The rule every failure here names, so a reader knows what was broken.
RULE = "DEL-R45"
#: The issue the operator stops, and the one that must run on untouched.
STOPPED, OTHER = 31, 32
#: The file each delivery's engine writes: the stopped one never commits its own.
FILES = {STOPPED: "stopped_work.py", OTHER: "other_work.py"}
DAY = "2026-12-30"
#: What an engine's end reports it used; the log refuses an end without it.
USED = {"engine_s": 60, "tokens": 1000, "money": {"amount": "0.01", "currency": "USD"}}

#: When the stopped engine edits: after the other one's commit, or in the same look as it.
AFTER_THE_OTHER_COMMITS, IN_THE_SAME_LOOK = "08:03:30", "08:02:00"

Script = dict[int, list[tuple[str, str, dict[str, object]]]]


def _script(stopped_edit: str) -> Script:
    """Each issue's scripted engine: (kind, time, extra fields), in the order they are played."""
    return {
        OTHER: [
            ("edit", "08:02:00", {"patch": "32.diff"}),
            ("commit", "08:02:30", {"message": "feat: Add the other work"}),
            ("end", "08:06:00", {"used": USED}),
        ],
        STOPPED: [
            ("edit", stopped_edit, {"patch": "31.diff"}),
            ("commit", "08:05:00", {"message": "feat: Add the stopped work"}),
            ("end", "08:07:00", {"used": USED}),
        ],
    }


def _at(clock: str) -> str:
    """One of the test's moments on its day, in UTC."""
    return f"{DAY}T{clock}Z"


def _git(cwd: pathlib.Path | None, *args: str) -> str:
    """Run git and require it to succeed."""
    command = ["git", *args] if cwd is None else ["git", "-C", str(cwd), *args]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, f"git {args} failed: {done.stderr}"
    return done.stdout


def _new_file_patch(repo: pathlib.Path, path: str) -> str:
    """The diff that adds ``path`` to the project, as ``git apply`` takes it; the copy stays as it was."""
    target = repo / path
    target.write_text(f"WORK = {path!r}\n", encoding="utf-8")
    _git(repo, "add", "-N", "--", path)
    diff = _git(repo, "diff", "--", path)
    _git(repo, "rm", "--cached", "--quiet", "--", path)
    target.unlink()
    return diff


def _issue(number: int) -> dict[str, object]:
    """One ready slice on the board folder, as ``gh issue view`` prints it."""
    body = (
        f"Short name: work {number}\n\n## Why\n\nThe project needs work {number}.\n\n"
        f"## Acceptance criteria\n\n- [ ] The project holds work {number}\n\n"
        f"## Depends on\n\n- nothing\n\n## Expected files\n\n- {FILES[number]}\n"
    )
    labels = [{"name": "ready"}, {"name": f"prio:{number - 30}"}, {"name": "type:delivery"}]
    return {
        "number": number,
        "title": f"Work {number}",
        "body": body,
        "labels": labels,
        "milestone": None,
        "state": "OPEN",
        "comments": [],
    }


def _write_board(board: pathlib.Path) -> None:
    """The board folder with both issues ready, the stopped one first in priority."""
    (board / "issues").mkdir(parents=True)
    cards = []
    for number in (STOPPED, OTHER):
        (board / "issues" / f"{number}.json").write_text(json.dumps(_issue(number)), encoding="utf-8")
        cards.append({"number": number, "column": "Ready", "now": "○ ready"})
    project = {"project": "example/shop", "stamp": _at("07:00:00"), "cards": cards}
    (board / "project.json").write_text(json.dumps(project), encoding="utf-8")


def _write_script(engine: pathlib.Path, repo: pathlib.Path, script: Script) -> None:
    """The engine script of both deliveries, with the patch each edit names beside it."""
    engine.mkdir()
    lines = [json.dumps({"schema": "dev-org.engine-script.v1"})]
    for number, steps in script.items():
        (engine / f"{number}.diff").write_text(_new_file_patch(repo, FILES[number]), encoding="utf-8")
        for do, clock, extra in steps:
            lines.append(json.dumps({"issue": number, "attempt": 1, "at": _at(clock), "do": do, **extra}))
    (engine / "script.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_project(repo: pathlib.Path, remote: pathlib.Path) -> None:
    """The project as a git copy on ``main``, pushed to a bare remote."""
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "dev-org test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("The shop.\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "chore: The shop before the deliveries")
    _git(None, "init", "-q", "--bare", "-b", "main", str(remote))
    _git(repo, "push", "-q", str(remote), "main")


@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """Two deliveries whose engines never edit in the same look."""
    return _make_rig(tmp_path, monkeypatch, _script(AFTER_THE_OTHER_COMMITS))


@pytest.fixture
def same_look_rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """Two deliveries whose engines edit and commit in the same look."""
    return _make_rig(tmp_path, monkeypatch, _script(IN_THE_SAME_LOOK))


def _make_rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, script: Script) -> pathlib.Path:
    """The seams of GEN-R44 for two deliveries, every folder under ``tmp_path``; the hub is refused."""
    (tmp_path / "github" / "pulls").mkdir(parents=True)
    _write_project(tmp_path / "repo", tmp_path / "github" / "remote.git")
    _write_board(tmp_path / "board")
    _write_script(tmp_path / "engine", tmp_path / "repo", script)
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv(BOARD_DIR_ENV, str(tmp_path / "board"))
    monkeypatch.setenv(GITHUB_DIR_ENV, str(tmp_path / "github"))
    monkeypatch.setenv(SCRIPT_ENV, str(tmp_path / "engine" / "script.jsonl"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv(CLOCK_ENV, _at("08:00:00"))
    monkeypatch.setattr(service, "_gh", _no_hub)
    # The closing count of what needs you (CLI-R25) never reads the real board here.
    monkeypatch.setattr(status, "issue_now", lambda _n: status.IssueNow(lines=[], needs_you=0))
    return tmp_path


def _no_hub() -> None:
    """A look that reaches the hub fails the test: the seams stand in for it."""
    msg = "the look reached the hub; the seams must stand in for it"
    raise AssertionError(msg)


def _look(rig: pathlib.Path, clock: str) -> None:
    """One ``dev-org start --once`` at a moment of the day (CLI-R39)."""
    os.environ[CLOCK_ENV] = _at(clock)
    assert cli.main(["start", "--once", "--workspace", str(rig / "repo")]) == 0


def _stop_while_both_run(rig: pathlib.Path) -> None:
    """Start both deliveries, let each engine edit, then ``dev-org stop 31`` while both run."""
    _look(rig, "08:00:00")  # picks the stopped one's issue, which comes first in priority
    _look(rig, "08:01:00")  # picks the other one's
    _look(rig, "08:03:00")  # the other one edits and commits
    _look(rig, "08:04:00")  # the stopped one edits and has not committed
    attempts = attempt_records.load_attempts(attempt_records.state_dir())
    assert all(attempt_records.is_running(attempts.get(str(n))) for n in (STOPPED, OTHER)), attempts
    os.environ[CLOCK_ENV] = _at("08:04:30")
    assert cli.main(["stop", str(STOPPED)]) == 0


def _records(rig: pathlib.Path, number: int, event_type: str) -> list[dict[str, object]]:
    """The payloads of one issue's records of one type, in the order they arrived."""
    log = FileLogStore(rig / "log", under_test=False)
    return [r.payload for r in log.read_all() if r.issue == number and r.event_type == event_type]


def _on_remote(rig: pathlib.Path, branch: str) -> list[str]:
    """The files of a branch on the bare remote."""
    return _git(rig / "github" / "remote.git", "ls-tree", "-r", "--name-only", branch).split()


def test_a_stop_ends_only_that_attempt_and_the_other_reaches_its_pull_request(rig: pathlib.Path) -> None:
    """AC1: after ``dev-org stop 31`` the stopped engine plays no step more, and #32 opens its PR."""
    _stop_while_both_run(rig)

    _look(rig, "08:08:00")  # past both engines' end: only the one still running may finish

    attempts = attempt_records.load_attempts(attempt_records.state_dir())
    stopped, other = attempts[str(STOPPED)], attempts[str(OTHER)]
    assert stopped["phase"] == "stopped", f"{RULE}: the stopped attempt ran on: {stopped}"
    assert stopped["played"] == 1, f"{RULE}: the stopped engine played on after the stop: {stopped}"
    assert _records(rig, STOPPED, "pr.opened") == [], f"{RULE}: the stopped attempt opened a pull request"
    assert other["phase"] == "checking", f"{RULE}: the other delivery did not reach its pull request: {other}"
    assert [p["pr"] for p in _records(rig, OTHER, "pr.opened")] == [int(other["pr"])]
    pushed = _on_remote(rig, str(other["branch"]))
    assert FILES[OTHER] in pushed, f"{RULE}: the other delivery's work was not pushed: {pushed}"
    assert FILES[STOPPED] not in pushed, f"{RULE}: the stopped work leaked into the other pull request"


def test_the_stopped_attempt_keeps_its_uncommitted_file_and_its_issue_can_be_picked_again(
    rig: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: the stopped engine's file stays uncommitted in the copy, and ``dev-org deliver 31`` starts it."""
    _stop_while_both_run(rig)
    _look(rig, "08:08:00")

    kept = rig / "repo" / FILES[STOPPED]
    assert kept.is_file(), f"DEL-R37: the stopped attempt's uncommitted file was lost: {kept}"
    status = _git(rig / "repo", "status", "--porcelain", "--", FILES[STOPPED])
    assert status.startswith("??"), f"DEL-R37: the stopped work was committed or removed: {status!r}"
    assert _records(rig, STOPPED, "work.committed") == []

    started = _deliver_again(monkeypatch)

    assert started == ["GH-31"], f"{RULE}: dev-org deliver did not start the stopped issue: {started}"
    attempts = attempt_records.load_attempts(attempt_records.state_dir())
    assert str(STOPPED) not in attempts, f"{RULE}: dev-org deliver left the stop's hold: {attempts}"
    assert attempts[str(OTHER)]["phase"] == "checking", f"{RULE}: dev-org deliver touched the other delivery"
    assert kept.is_file(), "DEL-R37: taking the stop off removed the kept work"


def _deliver_again(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Run ``dev-org deliver 31`` with the hub's board check and delivery stood in for; what it started."""
    started: list[str] = []

    def hub_delivery(_args: object, *, external_id: str) -> int:
        started.append(external_id)
        return 0

    monkeypatch.setattr(deliver_guard, "guard_deliverable", lambda *_a, **_k: None)
    monkeypatch.setattr(delivery_wiring, "_run_delivery", hub_delivery)
    assert cli.main(["deliver", str(STOPPED)]) == 0
    return started


def test_the_log_ends_the_stopped_attempt_once_as_stopped_by_the_operator_and_never_the_other(
    rig: pathlib.Path,
) -> None:
    """AC3: one ``delivery.finished`` for #31 with ``stopped_by_operator``, and none for #32."""
    _stop_while_both_run(rig)
    _look(rig, "08:08:00")
    assert cli.main(["stop", str(STOPPED)]) == 1  # a second stop finds nothing running and writes nothing

    ends = _records(rig, STOPPED, "delivery.finished")
    assert [(e["outcome"], e["reason"]) for e in ends] == [("stopped", "stopped_by_operator")], ends
    assert _records(rig, OTHER, "delivery.finished") == [], f"{RULE}: the stop ended the other delivery"


@pytest.mark.xfail(
    strict=True, reason="the scripted loop runs every delivery in one working copy (issue #5909)"
)
def test_a_stopped_attempts_uncommitted_file_stays_out_of_the_other_pull_request(
    same_look_rig: pathlib.Path,
) -> None:
    """When both engines play in one look, the other's commit must not take the stopped engine's file."""
    _stop_while_both_run(same_look_rig)
    _look(same_look_rig, "08:08:00")

    other = attempt_records.load_attempts(attempt_records.state_dir())[str(OTHER)]
    pushed = _on_remote(same_look_rig, str(other["branch"]))
    assert FILES[STOPPED] not in pushed, f"{RULE}: the stopped work leaked into the other pull request"
