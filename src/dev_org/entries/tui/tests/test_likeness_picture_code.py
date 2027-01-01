"""A change only to the code that takes the pictures skips the likeness wait (issue #3329).

On 23 December PR #3290 waited two hours for a likeness check nobody was asked
for. Its only file under the terminal view was ``shots_tabs.py``, which takes
the pull-request pictures. The hold was silent because the merge pass called
comment and label operations that the real GitHub adapter does not have.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.merge.gate import likeness_refusal, likeness_screens, merge_pass
from dev_org.core.merge.gate.merge_pass import LIKENESS_LABEL, hold_for_likeness
from dev_org.entries.tui import shots, shots_tabs

if TYPE_CHECKING:
    from types import ModuleType

SAME = {"needs@80": "Needs you", "org@80": "Organisation"}
#: The files of PR #3290, less its tests.
PICTURE_CODE = ["src/dev_org/core/observe/watch/stall/watch.py", "src/dev_org/entries/tui/shots_tabs.py"]


class RecordedGitHub(GitHubAdapter):
    """The real adapter with its reads fixed and its writes to GitHub recorded."""

    def __init__(self, files: list[str], head: dict[str, str] | None) -> None:
        self.repo = "o/r"
        self.files = files
        self.head = head
        self.comments: list[str] = []
        self.labels: list[str] = []

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return self.files

    def pr_file_changes(self, *, pr: str) -> list[dict[str, str]]:
        del pr
        return [{"filename": name, "status": "modified", "patch": "+x", "sha": ""} for name in self.files]

    def screen_texts(self, *, pr: str) -> dict[str, dict[str, str]]:
        if self.head is None:
            msg = f"screens of PR #{pr} not rendered"
            raise RuntimeError(msg)
        return {"main": SAME, "head": self.head}

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        assert (method, path) == ("POST", "/repos/o/r/issues/3290/comments")
        self.comments.append(str((body or {})["body"]))
        return {}

    def _api_list(self, method: str, path: str, *, body: Any = None) -> list[dict[str, Any]]:
        assert (method, path) == ("POST", "/repos/o/r/issues/3290/labels")
        self.labels.extend(body["labels"])
        return []


def _pass(github: RecordedGitHub, tmp_path: Path) -> dict[str, object]:
    snapshot = {"number": "3290", "head_sha": "h1", "labels": list(github.labels)}
    return hold_for_likeness([snapshot], github, state_path=tmp_path / "state.json")[0]


@pytest.mark.parametrize("name", ["shots.py", "shots_tabs.py"])
def test_a_picture_code_only_pr_with_the_same_screens_is_not_held(tmp_path: Path, name: str) -> None:
    github = RecordedGitHub([PICTURE_CODE[0], f"src/dev_org/entries/tui/{name}"], SAME)
    for _ in range(2):
        assert not _pass(github, tmp_path).get("needs_human")
    assert github.labels == [LIKENESS_LABEL]
    assert len(github.comments) == 1


@pytest.mark.parametrize(
    ("files", "head", "named", "unnamed"),
    [
        (["src/dev_org/entries/tui/needs.py"], {**SAME, "needs@80": "New row"}, "needs@80", "org@80"),
        (PICTURE_CODE, {**SAME, "needs@80": "New row"}, "needs@80", "org@80"),
        (["src/dev_org/entries/tui/upkeep.py"], {**SAME, "tab-upkeep@120": "x"}, "tab-upkeep", "tab-stats"),
        (
            [*PICTURE_CODE, "src/dev_org/entries/tui/stats.py"],
            {**SAME, "tab-stats@120": "x"},
            "tab-stats",
            "versions",
        ),
        (
            [*PICTURE_CODE, "src/dev_org/entries/tui/shots_stats.json"],
            {**SAME, "stats-main-red@120": "x"},
            "stats-main-red",
            "versions",
        ),
        (["docs/design/tui-demo/shots/real/project-shop.svg"], SAME, "tab-stats", "versions"),
        (["src/dev_org/entries/tui/needs.py"], None, "needs, follow", "@80"),
    ],
)
def test_a_held_pr_gets_one_comment_naming_the_screens(
    tmp_path: Path, files: list[str], head: dict[str, str] | None, named: str, unnamed: str
) -> None:
    github = RecordedGitHub(files, head)
    for _ in range(3):
        assert _pass(github, tmp_path)["likeness_wait"]
    assert github.labels == []
    assert len(github.comments) == 1
    assert named in github.comments[0]
    assert unnamed not in github.comments[0]
    assert LIKENESS_LABEL in github.comments[0]


def test_picture_code_passes_the_gate_and_a_real_screen_change_is_held(tmp_path: Path) -> None:
    picture = RecordedGitHub(PICTURE_CODE, SAME)
    screen = RecordedGitHub(["src/dev_org/entries/tui/needs.py"], {**SAME, "needs@80": "New row"})
    assert not _pass(picture, tmp_path / "picture").get("needs_human")
    assert _pass(screen, tmp_path / "screen")["needs_human"]


def test_a_comment_too_long_for_github_still_names_the_screens(tmp_path: Path) -> None:
    github = RecordedGitHub(["src/dev_org/entries/tui/needs.py"], {**SAME, "needs@80": "x" * 70_000})
    _pass(github, tmp_path)
    assert "needs@80" in github.comments[0]
    assert len(github.comments[0]) < 65_536


def test_the_wait_comment_is_never_read_as_the_persons_words(tmp_path: Path) -> None:
    github = RecordedGitHub(["src/dev_org/entries/tui/upkeep.py"], SAME)
    _pass(github, tmp_path)

    class Comments:
        def issue_comments(self, _number: str) -> list[str]:
            return ["Make it wider.", *github.comments]

    assert likeness_refusal.person_comment(Comments(), "3290") == "Make it wider."


def test_the_named_screens_are_the_ones_the_view_pictures() -> None:
    assert shots.SCREENS == likeness_screens.VIEW_SCREENS
    assert tuple(f"tab-{name}" for name in shots_tabs.TABS) == likeness_screens.PROJECT_TABS


@pytest.mark.parametrize("module", [merge_pass, likeness_refusal])
def test_every_operation_the_gate_calls_exists_on_the_real_adapter(module: ModuleType) -> None:
    tree = ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    named = [node.args[1] for node in calls if isinstance(node.func, ast.Name) and node.func.id == "_call"]
    operations = {arg.value for arg in named if isinstance(arg, ast.Constant)}
    assert "add_issue_comment" in operations
    assert [name for name in operations if not hasattr(GitHubAdapter, str(name))] == []
