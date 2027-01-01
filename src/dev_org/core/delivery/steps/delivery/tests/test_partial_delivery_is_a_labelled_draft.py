"""A partial delivery opens a draft labelled ``partial``; a complete one does not (DEL-R6, issue #5915).

Each test runs one whole ``deliver`` in a real git working copy with a bare
origin, a stand-in engine and a gateway double that records every pull
request it is asked to open, so the request GitHub would receive is checked
as it leaves the runner.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
from typing import Any, cast

from dev_org.adapters.agents.protocol import DeliveryPartialError
from dev_org.core.delivery.steps.delivery import LABEL_PARTIAL, DeliveryRunner

ISSUE = "GH-5915"


def _git(where: pathlib.Path, *args: str) -> str:
    """Run git in a folder and return stdout; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A working copy with one commit on main and a bare origin."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    (work / "docs").mkdir()
    (work / "docs" / "README.md").write_text("Docs root.\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-u", "origin", "main")
    return work


class _Gateway:
    """A GitHub gateway double that records each pull request asked for."""

    def __init__(self) -> None:
        """Start with no pull requests."""
        self.opened: list[dict[str, object]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def open_pr(self, **fields: object) -> str:
        """Record the request and answer with a new pull request's name."""
        self.opened.append(fields)
        return f"PR-{len(self.opened)}"

    def find_pr(self, *, branch: str) -> str | None:
        """No pull request is open before the delivery."""
        del branch
        return None


def _commit_step(workspace: str) -> str:
    """Commit one docs change in the working copy and return its head."""
    where = pathlib.Path(workspace)
    (where / "docs" / "step.md").write_text("A step.\n")
    _git(where, "add", ".")
    _git(where, "commit", "-m", "docs: Add a step to the docs")
    return _git(where, "rev-parse", "HEAD").strip()


class _OutOfTimeEngine:
    """An engine that commits some work and then runs out of time."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit one step, then report the budget reached."""
        del task, attempt, mandate, budget
        head = _commit_step(workspace)
        raise DeliveryPartialError(head, reason="the delivery ran out of time before the issue was complete")


class _CompleteEngine:
    """An engine that commits its work and finishes."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit one step and return its head."""
        del task, attempt, mandate, budget
        return _commit_step(workspace)


def _deliver(tmp_path: pathlib.Path, engine: object) -> tuple[_Gateway, dict[str, object]]:
    """Run one delivery of the issue with the engine; the gateway and the result."""
    gateway = _Gateway()
    runner = DeliveryRunner(
        workspace=_repo(tmp_path),
        gateway=cast("Any", gateway),
        engine=cast("Any", engine),
        engine_budget_s=60,
        worktrees_root=tmp_path / "trees",
    )
    return gateway, runner.deliver(external_id=ISSUE)


def _last_line(body: object) -> str:
    """The last line of a pull request body that has text on it."""
    return str(body).rstrip().splitlines()[-1].strip()


def test_an_out_of_time_delivery_opens_one_draft_labelled_partial(tmp_path: pathlib.Path) -> None:
    """AC1: exactly one pull request is opened, as a draft carrying ``partial``."""
    gateway, result = _deliver(tmp_path, _OutOfTimeEngine())

    assert result["partial"] is True
    assert len(gateway.opened) == 1
    opened = gateway.opened[0]
    assert opened["draft"] is True
    assert LABEL_PARTIAL in cast("tuple[str, ...]", opened["labels"])


def test_a_partial_draft_body_ends_on_the_part_of_line(tmp_path: pathlib.Path) -> None:
    """AC2: the body's last line keeps the issue open and no line closes it."""
    gateway, _ = _deliver(tmp_path, _OutOfTimeEngine())

    body = str(gateway.opened[0]["body"])
    assert _last_line(body) == "Part of #5915, which stays open."
    assert re.search(r"(?im)^\s*(closes|fixes|resolves)\b", body) is None


def test_a_complete_delivery_opens_a_ready_pull_request_without_partial(tmp_path: pathlib.Path) -> None:
    """AC3: a delivery that ends complete is not a draft and has no ``partial`` label."""
    gateway, result = _deliver(tmp_path, _CompleteEngine())

    assert not result.get("partial")
    assert len(gateway.opened) == 1
    opened = gateway.opened[0]
    assert opened["draft"] is False
    assert LABEL_PARTIAL not in cast("tuple[str, ...]", opened["labels"])
    assert _last_line(opened["body"]) == "Closes #5915"
