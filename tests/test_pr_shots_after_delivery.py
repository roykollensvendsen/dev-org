"""A delivery posts the view's pictures on its own pull request (issue #1428)."""

from __future__ import annotations

import ast
import io
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console

from dev_org.adapters.gateway import pr_shots
from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.delivery.attempts import delivery_hooks

if TYPE_CHECKING:
    from collections.abc import Sequence

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
HEAD = "b" * 40
#: Where the head leaves main: "before" is drawn here, never at today's main (issue #5714).
BASE = "c" * 40


def terminal(words: str) -> str:
    """A picture of a terminal showing ``words``, written by Rich as the view's pictures are."""
    console = Console(record=True, width=30, height=2, file=io.StringIO())
    console.print(words)
    return console.export_svg(title="screen")


OLD, NEW, SAME = terminal("home, old"), terminal("home, new"), terminal("help")


class FakeHost:
    """A forge that keeps files and descriptions in memory."""

    def __init__(self) -> None:
        self.repo = "owner/repo"
        self.files: dict[str, bytes] = {}
        #: Each description written, with its pull request.
        self.edits: list[tuple[str, str]] = []

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        assert branch == pr_shots.BRANCH
        assert message
        self.files[path] = content

    def pr_body(self, pr: str) -> str:
        return self.edits[-1][1] if self.edits else f"Intent of PR #{pr}.\n"

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.edits.append((pr, body))


class FakeRunner:
    """Answers git and draws pictures as if each checkout held its own code."""

    def __init__(self) -> None:
        self.ran: list[list[str]] = []
        self.trees: dict[Path, str] = {}

    def __call__(self, cmd: Sequence[str], cwd: Path) -> None:
        cmd = list(cmd)
        self.ran.append(cmd)
        if cmd[:3] == ["git", "worktree", "add"]:
            tree = Path(cmd[-2])
            tree.mkdir(parents=True)
            self.trees[tree] = cmd[-1]
            return
        if cmd[:3] == ["git", "worktree", "remove"]:
            return
        if cmd[0] == "sh":  # git merge-base, its answer written to the file named after the script
            Path(cmd[4]).write_text(BASE + "\n")
            return
        out = Path(cmd[-1])
        out.mkdir(parents=True)
        ref = self.trees[cwd]
        (out / "home.svg").write_text(NEW if ref == HEAD else OLD)
        (out / "help.svg").write_text(SAME)


class FakeDelivery:
    """A delivery runner that opened a pull request."""

    def __init__(self, result: dict[str, object]) -> None:
        self.result = result

    def deliver(self, *, external_id: str, attempt_id: str | None = None) -> dict[str, object]:
        assert external_id == "GH-1428"
        assert attempt_id == "a-1"
        return self.result


def _deliver(changed: Sequence[str], tmp_path: Path) -> tuple[FakeHost, FakeRunner, list[dict[str, object]]]:
    host, runner = FakeHost(), FakeRunner()
    traced: list[dict[str, object]] = []
    asked: list[str] = []

    def files(pr: str) -> Sequence[str]:
        asked.append(pr)
        return changed

    after = pr_shots.AfterDelivery(host, files, tmp_path, traced.append, runner)
    opened = FakeDelivery({"pr": "1500", "verified_head": HEAD, "branch": "dev-org/1428"})
    result = delivery_hooks.deliver_then(opened, after, external_id="GH-1428", attempt_id="a-1")
    assert result["pr"] == "1500"
    assert asked == ["1500"]
    return host, runner, traced


def test_a_delivery_that_changes_the_view_posts_its_pictures(tmp_path: Path) -> None:
    host, runner, traced = _deliver(["src/dev_org/entries/tui/top.py", "tests/test_top.py"], tmp_path)
    assert [pr for pr, _ in host.edits] == ["1500"]
    body = host.edits[0][1]
    assert body.startswith("Intent of PR #1500.\n\n<!-- before-and-after:start -->\n## Before and after\n")
    assert "#### home" in body
    assert "Unchanged: help." in body
    folder = pr_shots.folder_for("1500", HEAD)
    assert host.files[f"{folder}/after/home.svg"] == NEW.encode()
    assert host.files[f"{folder}/before/home.svg"] == OLD.encode()
    assert b"BEFORE (main)" in host.files[f"{folder}/compare/home.svg"]
    assert sum(cmd[:3] == ["git", "worktree", "remove"] for cmd in runner.ran) == 2
    assert sorted(runner.trees.values()) == [HEAD, BASE]
    assert {"event": "pr_shots_posted", "pr": "1500", "head": HEAD, "changed": ["home"]} in traced


def test_the_throwaway_checkouts_sit_beside_the_delivery_checkout(tmp_path: Path) -> None:
    checkout = tmp_path / "attempt"
    checkout.mkdir()
    _, runner, _ = _deliver(["src/dev_org/entries/tui/top.py"], checkout)
    trees = [Path(cmd[4]) for cmd in runner.ran if cmd[:3] == ["git", "worktree", "add"]]
    assert len(trees) == 2
    assert all(tree.parent.parent == tmp_path for tree in trees)


def test_a_delivery_that_leaves_the_view_alone_posts_no_pictures(tmp_path: Path) -> None:
    host, runner, _ = _deliver(["src/dev_org/model/board/board.py", "docs/readme.md"], tmp_path)
    assert host.edits == []
    assert host.files == {}
    assert runner.ran == []


def test_a_delivery_that_opened_no_pull_request_runs_no_step() -> None:
    calls: list[tuple[str, str]] = []

    def after(*, pr: str, head: str) -> None:
        calls.append((pr, head))

    delivery_hooks.deliver_then(FakeDelivery({"pr": None}), after, external_id="GH-1428", attempt_id="a-1")
    assert calls == []


def test_the_core_reaches_the_pictures_only_through_its_own_protocol() -> None:
    tree = ast.parse((SRC / "core" / "delivery" / "attempts" / "delivery_hooks.py").read_text())
    imported = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)] + [
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    ]
    assert not [m for m in imported if m.startswith(("dev_org.adapters.gateway", "dev_org.adapters.agents"))]
    run = (
        SRC / "service" / "delivery" / "attempts" / "run.py"
    ).read_text()  # the engine run of a delivery (issue #2209)
    assert "delivery_hooks.deliver_then(" in run
    assert '"after_delivery"' in run
    assert callable(GitHubAdapter.after_delivery)
