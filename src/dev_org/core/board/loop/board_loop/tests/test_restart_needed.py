"""The loop's own code watch restarts only for a change that needs it (DEL-R58, issue #5532).

A hub without the night watch watches its own checkout. Each test runs the
real loop with the watch ``dev-org work --loop`` builds over a throwaway git
checkout, and lands a commit while a delivery runs.
"""

from __future__ import annotations

import argparse
import subprocess
import time
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.run.machines.hub_upgrade import RESTART_OWNER_ENV
from dev_org.entries.commands import upgrade
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pathlib


def _git(cwd: pathlib.Path, *words: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *words],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def _commit(repo: pathlib.Path, path: str, message: str = "change") -> str:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(message)
    _git(repo, "add", path)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A checkout the loop runs from, owning its own restarts."""
    monkeypatch.delenv(RESTART_OWNER_ENV, raising=False)
    root = tmp_path / "hub"
    root.mkdir()
    _git(root, "init", "-q")
    _commit(root, "README.md", "first")
    return root


def _slice(number: str) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body)


def _run_loop(repo: pathlib.Path, landed: list[tuple[str, str]]) -> tuple[upgrade.HubWatch, list[str]]:
    """Run the loop over three slices; each delivery lands one ``(path, message)`` commit.

    The loop runs until the code watch stops it or every slice is delivered,
    never for a fixed number of cycles: a delivery runs on its own lane, so a
    slow one on a busy machine used to outlast the cycles and the last slice
    never started.
    """
    hub = upgrade.HubWatch.for_loop(argparse.Namespace(loop=True), lambda: 0, lambda _k, _p: None, root=repo)
    finished: list[str] = []

    def deliver(issue: BoardIssue) -> str:
        if landed:
            _commit(repo, *landed.pop(0))
        finished.append(issue.external_id)
        return ""

    loop = BoardLoop(
        fetch=lambda: [_slice(str(n)) for n in range(1, 4) if str(n) not in finished],
        deliver=deliver,
        on_event=lambda _k, _p: None,
        stop_requested=hub.wrap(lambda: "all delivered" if len(finished) == 3 else None),
        max_concurrent=1,
    )
    # The bound only keeps a broken loop from hanging the suite: about 20 seconds.
    loop.run(max_cycles=2000, sleep=lambda _s: time.sleep(0.01), interval_s=0)
    return hub, finished


def test_a_source_change_restarts_the_loop_after_the_running_delivery(repo: pathlib.Path) -> None:
    """AC1: a change to the program stops the loop at the boundary, and it starts again on it."""
    hub, finished = _run_loop(repo, [("src/dev_org/app.py", "feat: app")])

    assert finished == ["1"]  # the delivery in flight finished; nothing more started
    assert hub.watch is not None
    assert hub.watch.moved_to == _git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("path", ["pyproject.toml", "uv.lock", "scripts/night-watch.sh"])
def test_dependencies_and_scripts_need_a_restart(repo: pathlib.Path, path: str) -> None:
    """AC1: the dependencies and the scripts the loop calls count as the program."""
    old = _git(repo, "rev-parse", "HEAD")
    new = _commit(repo, path)

    assert upgrade.restart_need_between(repo, old, new).restart


def test_docs_and_tests_only_keep_the_loop_running_with_one_line(
    repo: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: the loop delivers on, and says once per new commit why it did not restart."""
    first = _git(repo, "rev-parse", "HEAD")
    hub, finished = _run_loop(repo, [("docs/guide.md", "docs: guide"), ("tests/test_a.py", "test: a")])

    assert finished == ["1", "2", "3"]
    assert hub.watch is not None
    assert hub.watch.moved_to is None
    head = _git(repo, "rev-parse", "HEAD")
    kept = [line for line in capsys.readouterr().out.splitlines() if "keeps running" in line]
    assert kept[-1] == (
        f"dev-org work: code moved {first[:12]} -> {head[:12]}; "
        "the loop keeps running: only docs/ and tests/ changed"
    )
    assert len(kept) == 2


def test_a_merged_change_that_asks_for_a_restart_gets_one(repo: pathlib.Path) -> None:
    """AC3: a body with ``Restart: yes`` restarts the loop even for a docs-only change."""
    hub, finished = _run_loop(repo, [("docs/hub.md", "docs: the hub reads this\n\nRestart: yes\n")])

    assert finished == ["1"]
    assert hub.watch is not None
    assert hub.watch.moved_to == _git(repo, "rev-parse", "HEAD")


def test_a_range_git_cannot_read_restarts(repo: pathlib.Path) -> None:
    """A missed restart runs old code, so an unreadable range restarts."""
    need = upgrade.restart_need_between(repo, "0" * 40, _git(repo, "rev-parse", "HEAD"))

    assert need.restart
    assert "cannot read" in need.reason
