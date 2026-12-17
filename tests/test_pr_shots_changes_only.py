"""Picture comments show only the screens that changed (issue #1422)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.gateway import pr_shots

if TYPE_CHECKING:
    from collections.abc import Sequence

MAIN = {"follow": "<svg>follow</svg>", "org": "<svg>org</svg>", "places": "<svg>places</svg>"}


class FakeGitHub:
    """A forge that keeps files per branch and comments per pull request."""

    def __init__(self) -> None:
        self.repo = "owner/repo"
        self.files: dict[tuple[str, str], bytes] = {}
        self.comments: list[tuple[str, str]] = []

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        assert message
        self.files[branch, path] = content

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _post(github: FakeGitHub, tmp_path: Path, head: str, after: dict[str, str]) -> bool:
    delivery = pr_shots.Delivery(
        pr="1500", head=head, main_checkout=tmp_path / "main", head_checkout=tmp_path / "head"
    )
    drawn = {delivery.main_checkout: MAIN, delivery.head_checkout: after}

    def run(cmd: Sequence[str], cwd: Path) -> None:
        out = Path(cmd[-1])
        out.mkdir(parents=True)
        for name, svg in drawn[cwd].items():
            (out / f"{name}.svg").write_text(svg)

    return pr_shots.post(github, delivery, lambda _e: None, run)


def test_unchanged_screens_are_named_and_not_shown(tmp_path: Path) -> None:
    github = FakeGitHub()
    assert _post(github, tmp_path, "a" * 40, {**MAIN, "org": "<svg>org, new</svg>"})
    [(_, body)] = github.comments
    assert "![org before]" in body
    assert "![org after]" in body
    assert "Unchanged: follow, places." in body
    assert "follow.svg" not in body
    assert "places.svg" not in body
    assert {path.rsplit("/", 1)[-1] for _, path in github.files} == {"org.svg"}


def test_a_new_push_adds_a_comment_for_its_head_and_keeps_the_old(tmp_path: Path) -> None:
    github = FakeGitHub()
    _post(github, tmp_path / "1", "a" * 40, {**MAIN, "org": "<svg>org, new</svg>"})
    first = list(github.comments)
    _post(github, tmp_path / "2", "b" * 40, {**MAIN, "places": "<svg>places, new</svg>"})
    assert github.comments[:1] == first
    assert len(github.comments) == 2
    assert "b" * 12 in github.comments[1][1]
    assert "a" * 12 not in github.comments[1][1]
    assert ("pr-shots", f"pr-1500/{'a' * 12}/after/org.svg") in github.files
    assert ("pr-shots", f"pr-1500/{'b' * 12}/after/places.svg") in github.files


def test_a_pr_with_no_changed_screen_gets_one_line_and_no_pictures(tmp_path: Path) -> None:
    github = FakeGitHub()
    assert _post(github, tmp_path, "c" * 40, dict(MAIN))
    [(_, body)] = github.comments
    assert body.count("\n") == 1
    assert body.endswith("\n")
    assert "No screen of the view changed" in body
    assert "c" * 12 in body
    assert "follow, org, places" in body
    assert "![" not in body
    assert ".svg" not in body
    assert github.files == {}
