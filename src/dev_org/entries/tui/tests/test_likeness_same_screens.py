"""A terminal-view PR whose screens draw the same never waits for likeness (issue #1789).

On 19.12 PR #1762 waited four hours for ``likeness:ok`` although its
screens were the same as main's. The merge pass now compares the text of
each screen on main and on the PR head: identical screens get the label
from dev-org with a comment, differing ones stay held with both pictures.
"""

from __future__ import annotations

import functools
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

import pytest

from dev_org.adapters.gateway.pr_shots import GitHubShotsMixin
from dev_org.core.merge.gate import likeness_screens
from dev_org.core.merge.gate.merge_pass import LIKENESS_LABEL, hold_for_likeness
from dev_org.entries.tui import shots, shots_views
from dev_org.entries.tui.quality.screen import QualityTab
from dev_org.entries.tui.shots import screen_text

if TYPE_CHECKING:
    from collections.abc import Sequence


class FakeGitHub:
    """One terminal-view PR, the screens rendered on each side, and the calls made."""

    def __init__(self, head_screens: dict[str, str]) -> None:
        self.main = {"needs@80": "Needs you\n  stalled", "needs@120": "Needs you   stalled"}
        self.head = head_screens
        self.files = ["src/dev_org/entries/tui/needs.py"]
        self.labels: list[tuple[str, str]] = []
        self.comments: list[tuple[str, str]] = []

    files: list[str]

    def pr_files(self, pr: str) -> list[str]:
        del pr
        return self.files

    def screen_texts(self, pr: str) -> dict[str, dict[str, str]]:
        del pr
        return {"main": self.main, "head": self.head}

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _pass(github: FakeGitHub, tmp_path: Path) -> dict[str, object]:
    snapshot = {"number": "1762", "head_sha": "h1", "labels": []}
    return hold_for_likeness([snapshot], github, state_path=tmp_path / "state.json")[0]


def test_a_tui_pr_that_draws_the_same_needs_no_likeness_wait(tmp_path: Path) -> None:
    same = FakeGitHub({"needs@80": "Needs you\n  stalled", "needs@120": "Needs you   stalled"})
    shaped = _pass(same, tmp_path / "same")
    assert not shaped.get("needs_human")
    assert LIKENESS_LABEL in shaped["labels"]  # type: ignore[operator]
    assert same.labels == [("1762", LIKENESS_LABEL)]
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


def test_a_pr_that_changes_only_a_recorded_stats_picture_waits_for_likeness(tmp_path: Path) -> None:
    same = FakeGitHub({"needs@80": "Needs you\n  stalled", "needs@120": "Needs you   stalled"})
    same.files = ["docs/design/tui-demo/shots/real/stats-merges.svg"]
    held = _pass(same, tmp_path)
    assert held["needs_human"]
    assert held["likeness_wait"]
    assert LIKENESS_LABEL not in held["labels"]  # type: ignore[operator]
    assert same.labels == []
    assert "stats-merges.svg" in same.comments[0][1]


def test_a_pr_that_changes_no_screen_passes_untouched(tmp_path: Path) -> None:
    github = FakeGitHub({})
    github.files = ["src/dev_org/core/merge_pass.py", "README.md"]
    shaped = _pass(github, tmp_path)
    assert not shaped.get("needs_human")
    assert github.labels == []
    assert github.comments == []


def test_a_pr_whose_screens_cannot_be_rendered_stays_held(tmp_path: Path) -> None:
    github = FakeGitHub({})
    github.main = {}
    held = _pass(github, tmp_path)
    assert held["needs_human"]
    assert github.labels == []
    assert len(github.comments) == 1


class RenderingGitHub(GitHubShotsMixin):
    """The real adapter's ``screen_texts`` on a PR that changes one view file (issue #2332).

    Git is recorded, never run; each side's render runs the real screenshot
    tool in this process. ``head_edit`` changes what the head's code draws.
    """

    repo = "o/r"
    git_calls: ClassVar[list[tuple[str, ...]]] = []

    def __init__(self, head_edit: str = "", *, broken: bool = False) -> None:
        self.head_edit = head_edit
        self.broken = broken
        self.head_texts: dict[str, str] | None = None
        self.files = ["src/dev_org/entries/tui/needs.py"]
        self.labels: list[tuple[str, str]] = []
        self.comments: list[tuple[str, str]] = []
        RenderingGitHub.git_calls.clear()

    def _authed_remote(self) -> str:
        return "file:///nowhere"

    def _api(self, method: str, path: str, *, body: object = None) -> dict[str, object]:
        """GitHub's API, never reached: the fake runner draws no pictures to push."""
        raise AssertionError((method, path, body))

    @staticmethod
    def _run_git(*args: str) -> None:
        RenderingGitHub.git_calls.append(args)

    @staticmethod
    def _run_git_in(folder: str, *args: str) -> None:
        RenderingGitHub.git_calls.append((folder, *args))

    def _run_quoted(self, cmd: Sequence[str], cwd: Path) -> None:
        if self.broken:
            raise subprocess.TimeoutExpired(cmd, 300)
        if cmd[0] == "sh":  # git merge-base or rev-parse, answered in the file after the script
            Path(cmd[4]).write_text(f"{cmd[6] if cmd[5] == 'merge-base' else 'h'}-sha\n", encoding="utf-8")
            return
        texts = _rendered()
        if cwd.name == "head" and self.head_texts is not None:
            texts = self.head_texts
        if cwd.name == "head" and self.head_edit:
            texts = {**texts, "needs@80": texts["needs@80"] + self.head_edit}
        Path(cmd[-1]).write_text(json.dumps(texts), encoding="utf-8")

    def pr_files(self, pr: str) -> list[str]:
        del pr
        return self.files

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


@functools.cache
def _rendered() -> dict[str, str]:
    """The real text of every screen, rendered once by the screenshot tool's ``--texts`` mode."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "texts.json"
        assert shots.main(["--texts", str(out)]) == 0
        return dict(json.loads(out.read_text(encoding="utf-8")))


def test_an_import_only_view_pr_is_labelled_by_the_merge_pass(tmp_path: Path) -> None:
    github = RenderingGitHub()
    shaped = _pass(github, tmp_path)  # type: ignore[arg-type]
    assert not shaped.get("needs_human")
    assert github.labels == [("1762", LIKENESS_LABEL)]
    assert "identical" in github.comments[0][1]
    assert any("pull/1762/head:likeness-head" in call for call in github.git_calls)
    wanted = {f"{name}@{width}" for name in shots.SCREENS for width in shots.LIKENESS_WIDTHS}
    assert wanted <= set(_rendered())


def test_a_view_pr_with_a_changed_screen_stays_held_with_both_pictures(tmp_path: Path) -> None:
    github = RenderingGitHub(head_edit="\nA NEW ROW")
    held = _pass(github, tmp_path)  # type: ignore[arg-type]
    assert held["needs_human"]
    assert github.labels == []
    body = github.comments[0][1]
    assert "needs@80" in body
    assert "main:" in body
    assert "this PR:" in body
    assert "A NEW ROW" in body


def test_a_render_that_fails_keeps_the_pr_held(tmp_path: Path) -> None:
    github = RenderingGitHub(broken=True)
    held = _pass(github, tmp_path)  # type: ignore[arg-type]
    assert held["needs_human"]
    assert github.labels == []


def test_screen_text_reads_the_words_of_a_picture() -> None:
    svg = '<svg><text x="0">Needs&#160;you</text><text x="9"> &amp; more</text></svg>'
    assert screen_text(svg) == "Needs you & more"


#: The file that draws the Sub-levels view, which PR #3974 only moved (issue #4022).
SUBLEVELS = "src/dev_org/entries/tui/quality/layers.py"


def _quality_views() -> list[str]:
    return [shots_views.key(view) for view in QualityTab.BUILT]


def test_every_quality_view_is_rendered_on_the_drafts_document_on_both_sides(tmp_path: Path) -> None:
    github = RenderingGitHub()
    github.files = [SUBLEVELS]
    assert not _pass(github, tmp_path).get("needs_human")  # type: ignore[arg-type]
    assert shots_views.DRAFT_DOC.parts[-4:] == ("docs", "design", "tui-demo", "quality-draft.json")
    assert shots_views.PREFIX == likeness_screens.QUALITY_PREFIX
    views = _quality_views()
    assert len(set(views)) == len(QualityTab.BUILT)
    assert all(_rendered()[view].strip() for view in views)
    sides = [call[-1] for call in github.git_calls if "worktree" in call]
    assert sides == ["origin/main-sha", "likeness-head"]  # main where the head leaves it (issue #5714)


def test_a_quality_pr_that_draws_the_same_is_labelled_naming_the_views(tmp_path: Path) -> None:
    github = RenderingGitHub()
    github.files = [SUBLEVELS]
    shaped = _pass(github, tmp_path)  # type: ignore[arg-type]
    assert not shaped.get("needs_human")
    assert github.labels == [("1762", LIKENESS_LABEL)]
    [(_, body)] = github.comments
    assert "Quality views compared" in body
    assert all(view in body for view in _quality_views())


def _one_cell_changed(text: str) -> str:
    place = next(i for i, char in enumerate(text) if char.isdigit())
    return text[:place] + ("1" if text[place] != "1" else "2") + text[place + 1 :]


def test_a_quality_view_changed_by_one_cell_keeps_the_pr_held_and_names_it(tmp_path: Path) -> None:
    view = shots_views.key("Sub-levels")
    texts = _rendered()
    edited = {**texts, view: _one_cell_changed(texts[view])}
    assert len(edited[view]) == len(texts[view])
    github = RenderingGitHub()
    github.files = [SUBLEVELS]
    github.head_texts = edited
    held = _pass(github, tmp_path)  # type: ignore[arg-type]
    assert held["needs_human"]
    assert github.labels == []
    opening = github.comments[0][1].splitlines()[1]
    assert f"{likeness_screens.DIFFER_TEXT}: {view}. " in opening
    assert f"### {view}" in github.comments[0][1]


#: The file PR #6465 changed by one import line, and the tabs it could change (issue #6474).
STATS_BOX = "src/dev_org/entries/tui/stats_box.py"
RECORDED_TABS = ("tab-stats@120", "tab-upkeep@120")


def test_a_stats_import_only_pr_is_labelled_comparing_the_stats_and_upkeep_tabs(tmp_path: Path) -> None:
    github = RenderingGitHub()
    github.files = [STATS_BOX]
    shaped = _pass(github, tmp_path)  # type: ignore[arg-type]
    assert not shaped.get("needs_human")
    assert github.labels == [("1762", LIKENESS_LABEL)]
    [(_, body)] = github.comments
    assert likeness_screens.SAME_TEXT in body
    assert "Project tabs compared on recorded numbers" in body
    assert all(tab in body for tab in RECORDED_TABS)
    assert "failed: disk full" in _rendered()["tab-upkeep@120"]
    assert all(_rendered()[tab].strip() for tab in RECORDED_TABS)


#: A digit in the words of one line of the terminal, not in the window's title.
_DIGIT_IN_TEXT = re.compile(r"(<text [^>]*-line-\d+\)\"[^>]*>[^<0-9&]*)([0-9])")


def _svg_digit_changed(svg: str) -> str:
    """The picture with the first digit a line of the terminal shows changed."""
    return _DIGIT_IN_TEXT.sub(lambda m: m[1] + ("1" if m[2] != "1" else "2"), svg, count=1)


@functools.cache
def _tab_pictures() -> dict[str, str]:
    return shots.take_tabs()


class PicturingGitHub(RenderingGitHub):
    """The rendering adapter that also draws the tabs' real pictures and records each one pushed."""

    def __init__(self, tab: str) -> None:
        super().__init__()
        self.tab = tab
        self.pushed: list[str] = []
        texts = _rendered()
        self.head_texts = {**texts, f"{tab}@120": _one_cell_changed(texts[f"{tab}@120"])}

    def _api(self, method: str, path: str, *, body: object = None) -> dict[str, object]:
        del body
        if method == "PUT":
            self.pushed.append(path)
        return {}

    def _run_quoted(self, cmd: Sequence[str], cwd: Path) -> None:
        if "--texts" in cmd or cmd[0] == "sh":
            super()._run_quoted(cmd, cwd)
            return
        out = Path(cmd[-1])
        out.mkdir(parents=True)
        for name, svg in _tab_pictures().items():
            drawn = _svg_digit_changed(svg) if cwd.name == "head" and name == self.tab else svg
            (out / f"{name}.svg").write_text(drawn, encoding="utf-8")


@pytest.mark.parametrize("tab", ["tab-stats", "tab-upkeep"])
def test_a_changed_stats_or_upkeep_tab_keeps_the_pr_held_with_both_pictures(tmp_path: Path, tab: str) -> None:
    github = PicturingGitHub(tab)
    github.files = [STATS_BOX if tab == "tab-stats" else "src/dev_org/entries/tui/upkeep.py"]
    held = _pass(github, tmp_path)  # type: ignore[arg-type]
    assert held["needs_human"]
    assert github.labels == []
    body = github.comments[0][1]
    assert f"{likeness_screens.DIFFER_TEXT}: {tab}@120. " in body
    assert f"![{tab}](https://raw.githubusercontent.com/o/r/" in body
    assert [path.rsplit("/", 1)[-1] for path in github.pushed] == [f"{tab}.svg"]
