"""The attempt after one that ran out of time starts from its tag (BOARD-R28 step 5, issue #6522).

The earlier attempt's committed work sits only under a ``partial/GH-<n>/<time>``
tag on origin; its branch is gone. The next delivery of the issue must start
from that tag, rebased onto the newest main, or from main when that conflicts.
"""

from __future__ import annotations

import pathlib
from typing import Any

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    StartsFromFreshMainEngine,
    _git,
    _git_out,
    _worktree_repo,
)
from dev_org.core.delivery.workspace.workspace import partial_start

_OLDER = "20261229T120000Z"
_NEWER = "20261230T120000Z"


def _tag_work(workspace: pathlib.Path, tag: str, files: dict[str, str]) -> None:
    """Commit ``files`` off main, keep them only as ``tag`` on origin, and drop the local refs."""
    _git(workspace, "checkout", "-b", "scratch", "main")
    for name, text in files.items():
        (workspace / name).write_text(text, encoding="utf-8")
        _git(workspace, "add", name)
    _git(workspace, "commit", "-m", "feat: Carry the earlier attempt's work")
    _git(workspace, "tag", tag)
    _git(workspace, "push", "origin", f"refs/tags/{tag}")
    _git(workspace, "tag", "-d", tag)
    _git(workspace, "checkout", "main")
    _git(workspace, "branch", "-D", "scratch")


def _move_main(workspace: pathlib.Path, name: str, text: str) -> None:
    """Move main on origin with one commit to ``name``."""
    (workspace / name).write_text(text, encoding="utf-8")
    _git(workspace, "add", name)
    _git(workspace, "commit", "-m", "fix: Main moves on")
    _git(workspace, "push", "origin", "main")


class _BuildsOnTagEngine:
    """An engine that asserts the tree holds the newest tag's work on the newest main."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Check the start, then commit the rest of the work."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        assert (where / "docs" / "newer.md").read_text(encoding="utf-8") == "newer work\n"
        assert (where / "docs" / "main.md").read_text(encoding="utf-8") == "main moved\n"
        rest = where / "docs" / "rest.md"
        if not rest.exists():  # a later turn of the same attempt finds the work done
            rest.write_text("the rest\n", encoding="utf-8")
            _git(where, "add", "docs/rest.md")
            _git(where, "commit", "-m", "docs: Finish the work")
        return _git_out(where, "rev-parse", "HEAD").strip()


def _deliver(workspace: pathlib.Path, root: pathlib.Path, engine: Any, issue: str) -> list[dict[str, object]]:
    """Deliver ``issue`` once through the real runner; the trace it wrote."""
    seen: list[dict[str, object]] = []
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=engine,
        engine_budget_s=30,
        worktrees_root=root,
        event_sink=seen.append,
    )
    runner.deliver(external_id=issue)
    return seen


def _events(seen: list[dict[str, object]], name: str) -> list[dict[str, object]]:
    return [record for record in seen if record.get("event_type") == name]


def test_the_next_attempt_starts_from_the_newest_tag_rebased_onto_main(tmp_path: pathlib.Path) -> None:
    """AC1: the branch holds the newest tag's commits on top of the newest main."""
    workspace, root = _worktree_repo(tmp_path)
    _tag_work(workspace, f"partial/GH-6522/{_OLDER}", {"docs/older.md": "older work\n"})
    _tag_work(workspace, f"partial/GH-6522/{_NEWER}", {"docs/newer.md": "newer work\n"})
    _move_main(workspace, "docs/main.md", "main moved\n")

    seen = _deliver(workspace, root, _BuildsOnTagEngine(), "GH-6522")

    started = _events(seen, partial_start.STARTED_EVENT)
    assert [record["payload"]["tag"] for record in started] == [f"partial/GH-6522/{_NEWER}"]  # type: ignore[index]
    assert _events(seen, partial_start.UNUSED_EVENT) == []


def test_a_tag_that_conflicts_with_main_leaves_the_attempt_on_main(tmp_path: pathlib.Path) -> None:
    """AC2: a conflicting tag is left out, the attempt starts from main, one record names it."""
    workspace, root = _worktree_repo(tmp_path)
    tag = f"partial/GH-6523/{_NEWER}"
    _tag_work(workspace, tag, {"docs/app.py": "earlier attempt's work\n"})
    _move_main(workspace, "docs/app.py", "main moved under the delivery\n")

    seen = _deliver(workspace, root, StartsFromFreshMainEngine(), "GH-6523")

    unused = _events(seen, partial_start.UNUSED_EVENT)
    assert len(unused) == 1
    assert unused[0]["payload"]["tag"] == tag  # type: ignore[index]
    assert _events(seen, partial_start.STARTED_EVENT) == []
