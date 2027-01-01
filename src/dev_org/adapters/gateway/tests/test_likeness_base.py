"""The likeness check draws "before" where the PR's head leaves main, never at today's main (issue #5714).

On 28.12 PR #4232 changed only a test, but its head was cut long before
main changed two screens, and the check showed main's own newer work as the
PR's change. These tests build that history in real git: a remote whose
main moved on after the PR's head was cut.
"""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console

from dev_org.adapters.gateway.pr_shots import AfterDelivery, ScreenTexts
from dev_org.core.merge.gate import likeness_screens

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The file whose words the fake screenshot tool draws as the ``needs`` screen.
SCREEN = "screen.txt"


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _clone_git(*args: str) -> None:
    _git(*args)


def _git_in(folder: str, *args: str) -> None:
    _git("-C", folder, *args)


def _commit(work: Path, path: str, text: str) -> str:
    (work / path).parent.mkdir(parents=True, exist_ok=True)
    (work / path).write_text(text, encoding="utf-8")
    _git("-C", str(work), "add", path)
    _git("-C", str(work), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", path)
    return _git("-C", str(work), "rev-parse", "HEAD")


def _history(tmp_path: Path, head_screen: str | None) -> tuple[str, str]:
    """A remote whose main changed the screen after PR 7's head was cut; the remote and the cut point."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    _git("init", "-q", "--bare", "-b", "main", str(remote))
    _git("init", "-q", "-b", "main", str(work))
    cut = _commit(work, SCREEN, "Needs you")
    _commit(work, "tests/test_limits_lesson_4228.py", "def test_one(): pass\n")
    if head_screen is not None:
        _commit(work, SCREEN, head_screen)
    _git("-C", str(work), "push", "-q", str(remote), "HEAD:refs/pull/7/head")
    _git("-C", str(work), "reset", "-q", "--hard", cut)
    _commit(work, SCREEN, "Needs you, and main's newer row")
    _git("-C", str(work), "push", "-q", str(remote), "HEAD:main")
    return str(remote), cut


def _terminal(words: str) -> str:
    console = Console(record=True, width=40, height=2, file=io.StringIO())
    console.print(words)
    return console.export_svg(title="screen")


def _runner(cmd: Sequence[str], cwd: Path) -> None:
    """Run git for real; draw the ``needs`` screen from the checkout's screen file."""
    cmd = list(cmd)
    if cmd[0] == "sh":
        subprocess.run(cmd, cwd=cwd, check=True)
        return
    words = (cwd / SCREEN).read_text(encoding="utf-8")
    out = Path(cmd[-1])
    if "--texts" in cmd:
        out.write_text(json.dumps({"needs@80": words}), encoding="utf-8")
        return
    out.mkdir(parents=True)
    (out / "needs.svg").write_text(_terminal(words), encoding="utf-8")


class Host:
    """The pictures branch in memory, refusing any change to the description."""

    repo = "o/r"

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        del branch, message
        self.files[path] = content

    def pr_body(self, pr: str) -> str:
        raise AssertionError(pr)

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        raise AssertionError((pr, body))


class Gateway:
    """The adapter's ``screen_texts``, on the real history."""

    def __init__(self, remote: str, host: Host) -> None:
        self.texts = ScreenTexts(remote, _clone_git, _git_in, _runner, host)

    def screen_texts(self, *, pr: str) -> dict[str, dict[str, str]]:
        return self.texts(pr)


def test_before_is_drawn_at_the_merge_base_of_the_head_and_main(tmp_path: Path) -> None:
    remote, cut = _history(tmp_path, head_screen=None)
    shots = ScreenTexts(remote, _clone_git, _git_in, _runner)("7")
    assert shots["base"] == {"commit": cut}
    assert shots["main"] == {"needs@80": "Needs you"}
    assert shots["head"] == {"needs@80": "Needs you"}


def test_a_test_only_pr_behind_a_main_whose_screens_changed_holds_nothing(tmp_path: Path) -> None:
    remote, cut = _history(tmp_path, head_screen=None)
    host = Host()
    outcome = likeness_screens.compare(Gateway(remote, host), "7")
    assert outcome is not None
    same, comment = outcome
    assert same
    assert likeness_screens.DIFFER_TEXT not in comment
    assert f"`{cut[:12]}`" in comment
    assert host.files == {}


def test_the_likeness_comment_shows_composed_pictures_and_names_the_before_commit(tmp_path: Path) -> None:
    remote, cut = _history(tmp_path, head_screen="Needs you, and the PR's own row")
    host = Host()
    outcome = likeness_screens.compare(Gateway(remote, host), "7")
    assert outcome is not None
    same, comment = outcome
    assert not same
    assert f"Before is main at `{cut[:12]}`" in comment
    [path] = host.files
    assert path.startswith("likeness-pr-7/")
    assert path.endswith("/compare/needs.svg")
    assert b"BEFORE (main)" in host.files[path]
    assert f"![needs](https://raw.githubusercontent.com/o/r/pr-shots/{path}?sanitize=true)" in comment
    assert "```" not in comment
    assert "main's newer row" not in comment


class DescriptionHost(Host):
    """The pictures branch in memory, keeping each description the pictures step writes."""

    def __init__(self) -> None:
        super().__init__()
        self.descriptions: list[str] = []

    def pr_body(self, pr: str) -> str:
        del pr
        return self.descriptions[-1] if self.descriptions else ""

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        del pr
        self.descriptions.append(body)


def _delivery_checkout(tmp_path: Path) -> tuple[Path, str]:
    """A delivery's clone whose ``origin/main`` moved on after its head was cut; the clone and the head."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    _git("init", "-q", "--bare", "-b", "main", str(remote))
    _git("init", "-q", "-b", "main", str(work))
    cut = _commit(work, SCREEN, "Needs")
    head = _commit(work, SCREEN, "Changed")
    _git("-C", str(work), "reset", "-q", "--hard", cut)
    _commit(work, SCREEN, "Newer")
    _git("-C", str(work), "push", "-q", str(remote), "HEAD:main")
    checkout = tmp_path / "delivery" / "checkout"
    _git("clone", "-q", str(remote), str(checkout))
    _git("-C", str(checkout), "fetch", "-q", str(work), head)
    return checkout, head


def test_the_pictures_section_draws_before_at_the_merge_base_not_today_main(tmp_path: Path) -> None:
    checkout, head = _delivery_checkout(tmp_path)
    host, events = DescriptionHost(), list[dict[str, object]]()
    step = AfterDelivery(
        host, lambda _pr: ["src/dev_org/entries/tui/view.py"], checkout, events.append, _real_runner
    )
    step(pr="7", head=head)
    before = [content for path, content in host.files.items() if "/before/" in path]
    assert len(before) == 1, events
    assert b"Needs" in before[0]
    assert all(b"Newer" not in content for content in host.files.values())
    assert len(host.descriptions) == 1


def _real_runner(cmd: Sequence[str], cwd: Path) -> None:
    """Run git for real; draw the ``needs`` picture from the checkout's screen file."""
    if cmd[0] in {"sh", "git"}:
        subprocess.run(list(cmd), cwd=cwd, check=True, capture_output=True)
        return
    out = Path(cmd[-1])
    out.mkdir(parents=True)
    (out / "needs.svg").write_text(_terminal((cwd / SCREEN).read_text(encoding="utf-8")), encoding="utf-8")
