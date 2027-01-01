"""An issue names the command a person runs to try the change, and the delivery runs it (issue #2855)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    _git,
    _make_runner,
    _workspace_with_pr_body_check,
)
from dev_org.model.slices.slice_parser import TRY_HEADING, parse_issue, try_command

ROOT = Path(__file__).resolve().parents[7]
SLICE = (
    "## Why\n\nWords.\n\n## Acceptance criteria\n\n- [ ] One\n- [ ] Two\n\n"
    "{part}## Expected files\n\n- src/a.py\n\n## Depends on\n\n- nothing\n"
)


@pytest.mark.parametrize(
    ("part", "command"),
    [
        ("`dev-org status`", "dev-org status"),
        ("Run this:\n\n- `dev-org status`", "dev-org status"),
        ("```bash\n$ dev-org status\n```", "dev-org status"),
        ("<!-- `dev-org status` -->", ""),
        ("Open `the page` and look.", ""),
    ],
)
def test_an_issue_names_the_command_to_try(part: str, command: str) -> None:
    """Criterion 1: the command is read, the issue still follows the grammar, and the form tells of it."""
    body = SLICE.format(part=f"{TRY_HEADING}\n\n{part}\n\n")

    assert try_command(body) == command
    assert parse_issue(body, labels=("type:delivery", "prio:1")).is_slice
    template = (ROOT / ".github/ISSUE_TEMPLATE/slice.md").read_text(encoding="utf-8")
    assert f"{TRY_HEADING}\n\n<!-- Optional. The one command a person runs" in template
    assert try_command(template) == ""


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """A git working copy with one commit on main."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def _delivered_body(workspace: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> tuple[str, bool]:
    """Deliver an issue naming ``command``, with the real body check in place."""
    _workspace_with_pr_body_check(workspace)
    _git(workspace, "add", "scripts")
    _git(workspace, "commit", "-q", "-m", "test: carry the pr-body gate on the base")
    runner, git = _make_runner(workspace, verify_commands=("echo own checks",))
    issue = {"external_id": "GH-77", "title": "Improve the docs", "body": f"{TRY_HEADING}\n\n`{command}`\n"}
    monkeypatch.setattr(FakeBoard, "read_issue", lambda *_: issue)
    result = runner.deliver(external_id="GH-77")
    return next(iter(git.bodies.values())), bool(result["draft"])


def test_a_delivery_runs_the_command_and_shows_what_it_printed(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2: the command runs after the checks and stands in the pull request."""
    body, draft = _delivered_body(workspace, monkeypatch, "printf 'hello\\n## there\\n'")

    checked = body.split("## How it was checked\n", 1)[1].split("\n## ", 1)[0]
    assert "`printf 'hello\\n## there\\n'`: passed" in checked
    assert "```text\n  hello\n  ## there\n```" in checked
    assert checked.index("echo own checks") < checked.index("Tried at")
    assert not draft


def test_a_command_that_fails_keeps_the_pull_request_a_draft(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A green suite is not enough when the user's own command fails."""
    body, draft = _delivered_body(workspace, monkeypatch, "echo broken; exit 3")

    assert "`echo broken; exit 3`: FAILED" in body
    assert "  broken\n" in body
    assert draft
