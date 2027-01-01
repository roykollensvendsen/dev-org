"""Work left by an aborted delivery is kept, not a stop (issue #1103).

On 16 December every attempt of issue #1040 refused within seconds because an
earlier, cut-off attempt had left uncommitted files on its branch, and the
reason never reached the trace. These tests show the work is now kept in a
stash, the delivery goes on, the trace names the restore command, and a stop
before the engine starts still ends with a ``delivery.ended`` event.
"""

from __future__ import annotations

import shlex
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.attempts import aborted_work
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeEngine,
    FakeGateway,
    FakeGit,
)
from dev_org.core.delivery.workspace.workspace import rebase

if TYPE_CHECKING:
    import pathlib


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def _runner(workspace: pathlib.Path, events: list[dict[str, object]]) -> tuple[DeliveryRunner, FakeGit]:
    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=FakeEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )
    return runner, git


def test_uncommitted_work_from_an_aborted_delivery_is_kept_and_the_delivery_goes_on(
    workspace: pathlib.Path,
) -> None:
    """The aborted work is stashed, the folder is cleaned, and the delivery completes."""
    events: list[dict[str, object]] = []
    runner, _ = _runner(workspace, events)
    runner.deliver(external_id="GH-77")
    (workspace / "docs" / "aborted.md").write_text("left by an aborted delivery\n")
    _git(workspace, "add", "docs/aborted.md")

    result = runner.deliver(external_id="GH-77")

    assert result["pr"]
    kept = [e for e in events if e["event_type"] == aborted_work.KEPT_EVENT]
    assert len(kept) == 1
    payload = kept[0]["payload"]
    assert isinstance(payload, dict)
    assert "GH-77" in str(payload["label"])
    assert payload["files"] == ["docs/aborted.md"]
    stashes = _git(workspace, "stash", "list", "--format=%H %gs")
    assert f"{payload['stash']} " in stashes
    assert "kept aborted work of GH-77" in stashes


def test_the_kept_event_names_a_command_that_restores_the_work(workspace: pathlib.Path) -> None:
    """Running the restore command from the trace brings the aborted file back."""
    events: list[dict[str, object]] = []
    runner, _ = _runner(workspace, events)
    runner.deliver(external_id="GH-78")
    (workspace / "docs" / "aborted.md").write_text("left by an aborted delivery\n")
    runner.deliver(external_id="GH-78")
    payload = next(e for e in events if e["event_type"] == aborted_work.KEPT_EVENT)["payload"]
    assert isinstance(payload, dict)
    assert not (workspace / "docs" / "aborted.md").exists()

    subprocess.run(shlex.split(str(payload["restore"])), check=True, capture_output=True)

    assert (workspace / "docs" / "aborted.md").read_text() == "left by an aborted delivery\n"


def test_a_stop_before_the_engine_starts_writes_delivery_ended(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delivery that stops while preparing its folder still ends in the trace."""
    events: list[dict[str, object]] = []
    runner, git = _runner(workspace, events)

    def conflicted(*_: object, **__: object) -> None:
        message = "catching up with main failed"
        raise DeliveryError(message)

    monkeypatch.setattr(rebase, "catch_up_with_main", conflicted)

    with pytest.raises(DeliveryError, match="catching up"):
        runner.deliver(external_id="GH-79")

    ended = [e for e in events if e["event_type"] == "delivery.ended"]
    assert len(ended) == 1
    payload = ended[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["step"] == "prepare"
    assert "catching up with main failed" in str(payload["reason"])
    assert payload["pr_opened"] is False
    assert not git.prs
