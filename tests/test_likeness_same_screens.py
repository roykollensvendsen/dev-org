"""A terminal-view PR whose screens draw the same never waits for likeness (issue #1789).

On 19.12 PR #1762 waited four hours for ``likeness:ok`` although its
screens were the same as main's. The merge pass now compares the text of
each screen on main and on the PR head: identical screens get the label
from dev-org with a comment, differing ones stay held with both pictures.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge_pass import LIKENESS_LABEL, hold_for_likeness
from dev_org.tui.shots import screen_text

if TYPE_CHECKING:
    from pathlib import Path


class FakeGitHub:
    """One terminal-view PR, the screens rendered on each side, and the calls made."""

    def __init__(self, head_screens: dict[str, str]) -> None:
        self.main = {"needs@80": "Needs you\n  stalled", "needs@120": "Needs you   stalled"}
        self.head = head_screens
        self.labels: list[tuple[str, tuple[str, ...]]] = []
        self.comments: list[tuple[str, str]] = []

    def pr_files(self, pr: str) -> list[str]:
        del pr
        return ["src/dev_org/tui/needs.py"]

    def screen_texts(self, pr: str) -> dict[str, dict[str, str]]:
        del pr
        return {"main": self.main, "head": self.head}

    def add_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        self.labels.append((pr, labels))

    def comment_pr(self, pr: str, body: str) -> None:
        self.comments.append((pr, body))


def _pass(github: FakeGitHub, tmp_path: Path) -> dict[str, object]:
    snapshot = {"number": "1762", "head_sha": "h1", "labels": []}
    return hold_for_likeness([snapshot], github, state_path=tmp_path / "state.json")[0]


def test_a_tui_pr_that_draws_the_same_needs_no_likeness_wait(tmp_path: Path) -> None:
    same = FakeGitHub({"needs@80": "Needs you\n  stalled", "needs@120": "Needs you   stalled"})
    shaped = _pass(same, tmp_path / "same")
    assert not shaped.get("needs_human")
    assert LIKENESS_LABEL in shaped["labels"]  # type: ignore[operator]
    assert same.labels == [("1762", (LIKENESS_LABEL,))]
    assert "identical" in same.comments[0][1]

    differ = FakeGitHub({"needs@80": "Needs you\n  stalled\n  new row", "needs@120": "Needs you   stalled"})
    held = _pass(differ, tmp_path / "differ")
    assert held["needs_human"]
    assert held["likeness_wait"]
    assert differ.labels == []
    body = differ.comments[0][1]
    assert "needs@80" in body
    assert "Needs you\n  stalled\n```" in body
    assert "new row" in body
    assert "needs@120" not in body


def test_a_pr_whose_screens_cannot_be_rendered_stays_held(tmp_path: Path) -> None:
    github = FakeGitHub({})
    github.main = {}
    held = _pass(github, tmp_path)
    assert held["needs_human"]
    assert github.labels == []
    assert github.comments == []


def test_screen_text_reads_the_words_of_a_picture() -> None:
    svg = '<svg><text x="0">Needs&#160;you</text><text x="9"> &amp; more</text></svg>'
    assert screen_text(svg) == "Needs you & more"
