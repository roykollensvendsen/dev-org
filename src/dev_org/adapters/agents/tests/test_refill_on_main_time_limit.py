"""Issue #5499: the refill's check of main gives up after a time limit (DEL-R51).

The check ran git with no time limit, so a hung git stopped the refill and
the look that waits on it. It now runs through ``run_git``'s limit; a git
that does not answer in time leaves the path unknown, and the draft naming it
is kept out with that reason, never filed as if main lacked the path.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.agents.groom import refill
from dev_org.adapters.agents.groom.refill import (
    UNKNOWN_ON_MAIN,
    RefillSource,
    RefillStep,
    on_main,
    remaining_modules,
)
from dev_org.foundation.support.git_run import GitTimeoutError
from dev_org.model.backlog.backlog_refill import REFILL_EVENT
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pathlib

    import pytest


def _git(folder: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


def _repo_with_main(folder: pathlib.Path) -> None:
    """A checkout whose ``origin/main`` holds ``src/held.py`` and the folder ``src/``."""
    _git(folder, "init", "-q")
    (folder / "src").mkdir()
    (folder / "src" / "held.py").write_text("x = 1\n")
    _git(folder, "add", "src/held.py")
    _git(folder, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "start")
    _git(folder, "update-ref", "refs/remotes/origin/main", "HEAD")


def _hang(*_args: object, **kwargs: object) -> None:
    raise subprocess.TimeoutExpired(cmd="git", timeout=float(str(kwargs.get("timeout", 0))))


def _git_hangs(*_args: object) -> None:
    """A ``run_git`` whose git ran past its time limit."""
    msg = "git ran past its time limit"
    raise GitTimeoutError(msg)


def test_the_check_of_main_runs_git_with_a_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[list[str], object]] = []

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append((args, kwargs.get("timeout")))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert on_main("src/held.py") is True
    ((args, timeout),) = seen
    assert args[-3:] == ["cat-file", "-e", "origin/main:src/held.py"]
    assert isinstance(timeout, int)
    assert timeout > 0


def test_a_git_that_answers_in_time_gives_the_same_verdicts(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _repo_with_main(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert on_main("src/held.py") is True
    assert on_main("src/") is True
    assert on_main("src/missing.py") is False
    assert on_main("lib/") is False


def test_a_git_that_does_not_answer_in_time_leaves_the_path_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _hang)
    assert on_main("src/held.py") is None


def _draft(title: str, creates: str) -> dict[str, object]:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
        f"## Expected files\n\n- {creates}\n\n## Depends on\n\n- nothing\n"
    )
    return {"epic": 7, "title": title, "priority": 2, "creates": [creates], "body": body}


def _epic() -> BoardIssue:
    return BoardIssue("7", "Grow", labels=frozenset({"type:epic"}), body="Grow the tool.")


def test_the_refill_keeps_out_a_draft_whose_path_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(refill, "run_git", _git_hangs)
    drafts = [_draft("Hung slice", "src/dev_org/hung.py")]
    source = RefillSource(ask=lambda _: "```json\n" + json.dumps(drafts) + "\n```", module_map=str)
    events: list[tuple[str, dict[str, object]]] = []
    step = RefillStep(source=source, file_issue=str, emit=lambda k, p: events.append((k, p)), lanes=lambda: 1)
    assert step([_epic()]) == []
    ((_, payload),) = [event for event in events if event[0] == REFILL_EVENT]
    assert payload["already_done"] == []
    assert payload["passed_over"] == [{"epic": "7", "title": "Hung slice", "why": UNKNOWN_ON_MAIN}]


def test_an_unknown_folder_is_not_listed_as_missing_from_main() -> None:
    module_map = "| hung | src/dev_org/hung/ | Waits. |\n| new | src/dev_org/new/ | Adds. |\n"
    verdicts = {"src/dev_org/hung/": None, "src/dev_org/new/": False}
    assert remaining_modules(module_map, verdicts.get) == ["- new (src/dev_org/new/): Adds."]
