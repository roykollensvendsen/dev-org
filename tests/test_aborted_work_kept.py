"""Work left by an aborted delivery is kept, not a stop (t-GH-1103).

On 16 December every attempt at one issue refused to start over the
uncommitted work an earlier, cut-off attempt had left, and the refusal was
written nowhere but the watch log. These tests show the work kept aside and
the delivery going on, the kept place in the trace with its restore command,
and a stop before the engine starts written as ``delivery.ended``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.test_delivery import (
    AcpLikeEngine,
    FakeBoard,
    FakeEngine,
    FakeGateway,
    FakeGit,
    _git,
    _git_out,
    _worktree_repo,
)

from dev_org.core.aborted_work import KEPT_EVENT
from dev_org.core.delivery import DeliveryError, DeliveryRunner

if TYPE_CHECKING:
    import pathlib


def _runner(
    workspace: pathlib.Path,
    events: list[dict[str, object]],
    worktrees_root: pathlib.Path | None = None,
    engine: object | None = None,
) -> DeliveryRunner:
    return DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=engine or FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=events.append,
    )


def test_uncommitted_work_is_kept_and_the_delivery_continues(tmp_path: pathlib.Path) -> None:
    workspace, worktrees_root = _worktree_repo(tmp_path)
    first = _runner(workspace, [], worktrees_root)
    branch = str(first.deliver(external_id="GH-1040")["branch"])
    tree = worktrees_root / branch
    # An attempt cut off by a restart left uncommitted work in its folder.
    (tree / "docs" / "aborted.md").write_text("half-done work\n")
    _git(tree, "add", "docs/aborted.md")

    events: list[dict[str, object]] = []
    # The engine commits everything in its folder, as a real session finishing the work would.
    result = _runner(workspace, events, worktrees_root, AcpLikeEngine()).deliver(external_id="GH-1040")

    assert result["pr"] == "PR-1"
    kept = [e for e in events if e.get("event_type") == KEPT_EVENT]
    assert len(kept) == 1
    payload = kept[0]["payload"]
    assert isinstance(payload, dict)
    ref = str(payload["ref"])
    assert ref.startswith("refs/kept/GH-1040/")
    assert payload["restore"] == f"git -C {workspace} stash apply {ref}"
    assert "docs/aborted.md" in payload["files"]
    # The kept place holds the work, and the new attempt built on it and committed it.
    assert "half-done work" in _git_out(workspace, "stash", "show", "-p", ref)
    assert "half-done work" in _git_out(tree, "show", "HEAD:docs/aborted.md")
    ended = [e for e in events if e.get("event_type") == "delivery.ended"]
    assert len(ended) == 1


def test_the_shared_folder_is_cleaned_and_the_work_kept(tmp_path: pathlib.Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    _runner(tmp_path, []).deliver(external_id="GH-77")
    (tmp_path / "docs" / "aborted.md").write_text("left behind\n")

    events: list[dict[str, object]] = []
    result = _runner(tmp_path, events).deliver(external_id="GH-77")

    assert result["pr"] == "PR-1"
    assert not (tmp_path / "docs" / "aborted.md").exists()
    payload = next(e for e in events if e.get("event_type") == KEPT_EVENT)["payload"]
    assert isinstance(payload, dict)
    assert "left behind" in _git_out(
        tmp_path, "stash", "show", "-p", "--include-untracked", str(payload["ref"])
    )


def test_a_stop_before_the_engine_starts_is_journaled(tmp_path: pathlib.Path) -> None:
    workspace, worktrees_root = _worktree_repo(tmp_path)
    # Work in the operator's own checkout is never moved; it still stops the delivery.
    (workspace / "docs" / "operator.md").write_text("the operator's own edit\n")

    events: list[dict[str, object]] = []
    with pytest.raises(DeliveryError, match="not the delivery's own"):
        _runner(workspace, events, worktrees_root).deliver(external_id="GH-5")

    assert (workspace / "docs" / "operator.md").exists()
    ended = [e for e in events if e.get("event_type") == "delivery.ended"]
    assert len(ended) == 1
    payload = ended[0]["payload"]
    assert isinstance(payload, dict)
    assert "not the delivery's own" in str(payload["reason"])
    assert payload["pr"] is None
