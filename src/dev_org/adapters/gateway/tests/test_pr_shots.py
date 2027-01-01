"""Before and after pictures of the view on a pull request (issue #1416)."""

from __future__ import annotations

import functools
import re
import subprocess
from pathlib import Path

from dev_org.adapters.gateway import pr_shots
from dev_org.adapters.gateway.pr_shots import demos
from dev_org.adapters.gateway.pr_shots.text import Comparison, pictures_body
from dev_org.entries.tui import shots, shots_tabs


@functools.cache
def _pictures() -> dict[str, str]:
    return shots.take()


class FakeGitHub:
    """A forge that keeps files per branch and one pull request's description."""

    def __init__(self, *, fail_put: bool = False) -> None:
        self.repo = "owner/repo"
        self.files: dict[tuple[str, str], bytes] = {}
        self.description = "Intent.\n"
        #: Each description written, with its pull request.
        self.edits: list[tuple[str, str]] = []
        self.fail_put = fail_put

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        assert message
        if self.fail_put:
            msg = "contents API refused"
            raise RuntimeError(msg)
        self.files[branch, path] = content

    def pr_body(self, pr: str) -> str:
        assert pr == "1500"
        return self.description

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.description = body
        self.edits.append((pr, body))


def _runner(drawn: dict[Path, dict[str, str]], ran: list[tuple[list[str], Path]]) -> pr_shots.Runner:
    """Run the pictures command as if in a checkout whose code draws ``drawn``."""

    def run(cmd: list[str] | tuple[str, ...], cwd: Path) -> None:
        ran.append((list(cmd), cwd))
        out = Path(cmd[-1])
        out.mkdir(parents=True)
        for name, svg in drawn[cwd].items():
            (out / f"{name}.svg").write_text(svg)

    return run  # type: ignore[return-value]


def _delivery(tmp_path: Path, head: str = "a" * 40) -> pr_shots.Delivery:
    return pr_shots.Delivery(
        pr="1500", head=head, main_checkout=tmp_path / "main", head_checkout=tmp_path / "head"
    )


def test_every_screen_is_drawn_at_120_by_35_the_same_each_time() -> None:
    pictures = _pictures()
    tabs = tuple(f"tab-{tab}" for tab in shots_tabs.TABS)
    screens = (*shots.SCREENS, *tabs, shots_tabs.RUST_PICTURE)
    assert tuple(pictures)[: len(screens)] == screens
    assert shots.SIZE == (120, 35)
    for svg in (pictures[name] for name in screens):
        rows = {float(y) for y in re.findall(r'<text [^>]*y="([0-9.]+)"', svg)}
        # The terminal's 35 rows, and the window title above them.
        assert len(rows) == 35 + 1
    assert shots.take() == pictures


def test_the_pictures_are_taken_from_main_and_from_the_head(tmp_path: Path) -> None:
    before = _pictures()
    after = {**before, "org": before["org"].replace("dev-org", "dev-0rg")}
    delivery = _delivery(tmp_path)
    ran: list[tuple[list[str], Path]] = []
    runner = _runner({delivery.main_checkout: before, delivery.head_checkout: after}, ran)
    assert pr_shots.post(FakeGitHub(), delivery, lambda _e: None, runner)
    assert [cwd for _, cwd in ran] == [delivery.main_checkout, delivery.head_checkout]
    shots_cmd = ["uv", "run", "--all-extras", "python", "-m", "dev_org.entries.tui.shots"]
    assert all(cmd[:6] == shots_cmd for cmd, _ in ran)


def test_changed_screens_are_pushed_and_shown_side_by_side(tmp_path: Path) -> None:
    before = _pictures()
    after = {**before, "org": before["org"].replace("dev-org", "dev-0rg")}
    delivery = _delivery(tmp_path)
    github = FakeGitHub()
    runner = _runner({delivery.main_checkout: before, delivery.head_checkout: after}, [])
    pr_shots.post(github, delivery, lambda _e: None, runner)
    folder = f"pr-1500/{'a' * 12}"
    composed = github.files.pop(("pr-shots", f"{folder}/compare/org.svg"))
    assert b"BEFORE (main)" in composed
    assert b"AFTER (this pull request)" in composed
    assert github.files == {
        ("pr-shots", f"{folder}/before/org.svg"): before["org"].encode(),
        ("pr-shots", f"{folder}/after/org.svg"): after["org"].encode(),
    }
    [(pr, body)] = github.edits
    assert pr == "1500"
    raw = "https://raw.githubusercontent.com/owner/repo/pr-shots"
    assert f"![org compare]({raw}/{folder}/compare/org.svg?sanitize=true)" in body


def test_unchanged_screens_are_named_not_shown(tmp_path: Path) -> None:
    before = _pictures()
    after = {**before, "org": before["org"].replace("dev-org", "dev-0rg")}
    delivery = _delivery(tmp_path)
    github = FakeGitHub()
    pr_shots.post(
        github,
        delivery,
        lambda _e: None,
        _runner({delivery.main_checkout: before, delivery.head_checkout: after}, []),
    )
    [(_, body)] = github.edits
    # The pictures are read in the order of their file names, ``.svg`` included.
    kept = sorted(f"{name}.svg" for name in before if name != "org" and not name.startswith("demo-"))
    unchanged = ", ".join(name.removesuffix(".svg") for name in kept)
    assert f"Unchanged: {unchanged}." in body
    assert "tab-quality-rust, tab-quality, tab-stats, tab-upkeep" in unchanged
    assert "demo-" not in body
    assert "places.svg" not in body
    assert not any("places" in path for _, path in github.files)


def test_a_new_push_rewrites_the_section_and_keeps_the_old_pictures(tmp_path: Path) -> None:
    before = _pictures()
    first = {**before, "org": before["org"].replace("dev-org", "dev-0rg")}
    second = {**before, "moves": before["moves"].replace("dev-org", "dev-0rg")}
    github = FakeGitHub()
    for head, after in (("a" * 40, first), ("b" * 40, second)):
        delivery = _delivery(tmp_path / head[0], head)
        runner = _runner({delivery.main_checkout: before, delivery.head_checkout: after}, [])
        pr_shots.post(github, delivery, lambda _e: None, runner)
    assert len(github.edits) == 2
    assert "aaaaaaaaaaaa" in github.edits[0][1]
    assert "bbbbbbbbbbbb" in github.description
    assert "aaaaaaaaaaaa" not in github.description
    assert ("pr-shots", f"pr-1500/{'a' * 12}/after/org.svg") in github.files
    assert ("pr-shots", f"pr-1500/{'b' * 12}/after/moves.svg") in github.files


def test_a_failure_is_traced_and_the_pr_says_the_pictures_are_missing(tmp_path: Path) -> None:
    delivery = _delivery(tmp_path)
    events: list[dict[str, object]] = []

    def broken(_cmd: object, _cwd: Path) -> None:
        raise subprocess.CalledProcessError(1, ["uv"], stderr="no textual")

    github = FakeGitHub()
    assert pr_shots.post(github, delivery, lambda e: events.append(dict(e)), broken) is False
    assert events[0]["event"] == "pr_shots_failed"
    [(_, body)] = github.edits
    assert "missing" in body


def test_a_refused_push_is_traced_and_never_raises(tmp_path: Path) -> None:
    before = _pictures()
    after = {**before, "org": before["org"].replace("dev-org", "dev-0rg")}
    delivery = _delivery(tmp_path)
    events: list[dict[str, object]] = []
    github = FakeGitHub(fail_put=True)
    runner = _runner({delivery.main_checkout: before, delivery.head_checkout: after}, [])
    assert pr_shots.post(github, delivery, lambda e: events.append(dict(e)), runner) is False
    assert "contents API refused" in str(events[0]["reason"])
    assert "missing" in github.description


def test_only_a_pr_that_changes_the_view_wants_pictures() -> None:
    assert pr_shots.wants_shots(["src/dev_org/entries/tui/top.py", "README.md"])
    assert not pr_shots.wants_shots(["src/dev_org/core/loop.py"])


RAW = "https://raw.githubusercontent.com/owner/repo/pr-shots"


def test_a_changed_quality_view_is_shown_beside_the_demos_picture(tmp_path: Path) -> None:
    before = _pictures()
    view = "quality-complexity"
    after = {**before, view: before[view].replace("Complexity", "Complexities")}
    delivery = _delivery(tmp_path)
    github = FakeGitHub()
    runner = _runner({delivery.main_checkout: before, delivery.head_checkout: after}, [])
    assert pr_shots.post(github, delivery, lambda _e: None, runner)
    folder = f"pr-1500/{'a' * 12}"
    assert ("pr-shots", f"{folder}/compare/{view}.svg") in github.files
    assert github.files[("pr-shots", f"{folder}/demo/{view}.svg")] == before[f"demo-{view}"].encode()
    [(_, body)] = github.edits
    assert f"![{view} compare]({RAW}/{folder}/compare/{view}.svg?sanitize=true)" in body
    assert f"![{view} demo]({RAW}/{folder}/demo/{view}.svg?sanitize=true)" in body
    assert "The approved demo's picture of the same view" in body


def test_a_screen_the_demo_lacks_shows_no_demo_picture() -> None:
    comparison = Comparison(("org", "quality-summary"), (), ("quality-summary",))
    body = pictures_body("owner/repo", "pr-1/abc", "abc", comparison)
    assert "org demo" not in body
    assert "quality-summary demo" in body


def test_demo_pictures_are_set_apart_and_never_compared() -> None:
    screens, demo = demos.split({"org": b"o", "demo-quality-summary": b"d"})
    assert screens == {"org": b"o"}
    assert demo == {"quality-summary": b"d"}
    assert demos.beside(Comparison(("org",), (), ()), demo).demos == ()
