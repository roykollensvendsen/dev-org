"""The description's pictures show only the screens that changed (issue #1422)."""

from __future__ import annotations

import io
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console

from dev_org.adapters.gateway import pr_shots
from dev_org.adapters.gateway.pr_shots.text import END, HEADING, START

if TYPE_CHECKING:
    from collections.abc import Sequence


def terminal(words: str) -> str:
    """A picture of a terminal showing ``words``, written by Rich as the view's pictures are."""
    console = Console(record=True, width=30, height=2, file=io.StringIO())
    console.print(words)
    return console.export_svg(title="screen")


MAIN = {name: terminal(name) for name in ("follow", "org", "places")}


class FakeGitHub:
    """A forge that keeps files per branch and one pull request's description."""

    def __init__(self) -> None:
        self.repo = "owner/repo"
        self.files: dict[tuple[str, str], bytes] = {}
        self.description = ""
        #: Each "Before and after" section written, with its pull request.
        self.sections: list[tuple[str, str]] = []

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        assert message
        self.files[branch, path] = content

    def pr_body(self, pr: str) -> str:
        assert pr == "1500"
        return self.description

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.description = body
        inside = body.split(START, 1)[1].split(END, 1)[0]
        self.sections.append((pr, inside.removeprefix(f"\n{HEADING}\n\n")))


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
    assert _post(github, tmp_path, "a" * 40, {**MAIN, "org": terminal("org, new")})
    [(_, body)] = github.sections
    assert "![org compare]" in body
    assert "Unchanged: follow, places." in body
    assert "follow.svg" not in body
    assert "places.svg" not in body
    assert {path.rsplit("/", 1)[-1] for _, path in github.files} == {"org.svg"}


def test_a_new_push_rewrites_the_section_for_its_head_and_keeps_the_old_pictures(tmp_path: Path) -> None:
    github = FakeGitHub()
    _post(github, tmp_path / "1", "a" * 40, {**MAIN, "org": terminal("org, new")})
    _post(github, tmp_path / "2", "b" * 40, {**MAIN, "places": terminal("places, new")})
    assert len(github.sections) == 2
    assert github.description.count(START) == 1
    assert "b" * 12 in github.description
    assert "a" * 12 not in github.description
    assert ("pr-shots", f"pr-1500/{'a' * 12}/after/org.svg") in github.files
    assert ("pr-shots", f"pr-1500/{'b' * 12}/after/places.svg") in github.files


def test_a_pr_with_no_changed_screen_gets_one_line_and_no_pictures(tmp_path: Path) -> None:
    github = FakeGitHub()
    assert _post(github, tmp_path, "c" * 40, dict(MAIN))
    [(_, body)] = github.sections
    assert body.count("\n") == 1
    assert body.endswith("\n")
    assert "No screen of the view changed" in body
    assert "c" * 12 in body
    assert "follow, org, places" in body
    assert "![" not in body
    assert ".svg" not in body
    assert github.files == {}
