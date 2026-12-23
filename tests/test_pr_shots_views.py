"""The picture comment shows a sub-view whose code changed, beside its approved demo (issue #3395)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.gateway import pr_shots, pr_shots_views

if TYPE_CHECKING:
    from collections.abc import Sequence

HOTSPOTS = "src/dev_org/tui/quality/hotspots.py"
DEMO = "docs/design/tui-demo/quality_demo.py"
MANIFEST = {
    "tab-quality": {"files": ["src/dev_org/tui/quality/rows.py"], "demo": DEMO},
    "tab-quality-hotspots": {"files": [HOTSPOTS], "demo": DEMO},
    "tab-quality-coupling-trend": {"files": ["src/dev_org/tui/quality/coupling_trend.py"], "demo": DEMO},
}
SIDE = {"tab-quality": "<svg>q</svg>", "tab-quality-hotspots": "<svg>h</svg>", "org": "<svg>o</svg>"}


class FakeGitHub:
    """A forge that keeps files per branch and comments per pull request."""

    def __init__(self) -> None:
        self.repo = "owner/repo"
        self.files: dict[str, bytes] = {}
        self.comments: list[str] = []

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        assert branch
        assert message
        self.files[path] = content

    def add_issue_comment(self, external_id: str, body: str) -> None:
        assert external_id
        self.comments.append(body)


def _post(tmp_path: Path, files: tuple[str, ...], *, demo_fails: bool = False) -> FakeGitHub:
    github = FakeGitHub()
    delivery = pr_shots.Delivery("3400", "b" * 40, tmp_path / "main", tmp_path / "head", files)

    def run(cmd: Sequence[str], cwd: Path) -> None:
        out = Path(cmd[-1])
        out.mkdir(parents=True)
        if "--demo" in cmd:
            if demo_fails:
                msg = "the demo would not start"
                raise RuntimeError(msg)
            (out / "tab-quality-hotspots.svg").write_text("<svg>demo h</svg>")
            return
        for name, svg in SIDE.items():
            (out / f"{name}.svg").write_text(svg)
        if cwd == delivery.head_checkout:
            (out / pr_shots_views.MANIFEST).write_text(json.dumps(MANIFEST))

    assert pr_shots.post(github, delivery, lambda _e: None, run)
    return github


def test_a_change_to_one_sub_views_code_shows_that_sub_view_beside_its_demo(tmp_path: Path) -> None:
    github = _post(tmp_path, (HOTSPOTS,))
    [body] = github.comments
    assert "| Screen | Before | After | Approved demo |" in body
    assert "tab-quality-hotspots (code changed, looks the same)" in body
    assert "![tab-quality-hotspots demo]" in body
    assert "pr-3400/bbbbbbbbbbbb/demo/tab-quality-hotspots.svg" in github.files
    assert "pr-3400/bbbbbbbbbbbb/after/tab-quality-hotspots.svg" in github.files
    assert "Unchanged: org, tab-quality." in body


def test_a_change_outside_the_sub_views_shows_no_sub_view(tmp_path: Path) -> None:
    github = _post(tmp_path, ("src/dev_org/core/flow/hourly.py",))
    [body] = github.comments
    assert body.startswith("No screen of the view changed")


def test_a_demo_that_cannot_be_drawn_is_named_and_the_pictures_still_post(tmp_path: Path) -> None:
    github = _post(tmp_path, (HOTSPOTS,), demo_fails=True)
    [body] = github.comments
    assert "![tab-quality-hotspots after]" in body
    assert "Approved demo" not in body
    assert "The approved demo could not be drawn: RuntimeError: the demo would not start" in body


def test_only_sub_views_named_by_the_changed_files_count_as_touched() -> None:
    views = {name: pr_shots_views.SubView((str(e["files"][0]),), DEMO) for name, e in MANIFEST.items()}
    assert pr_shots_views.touched(views, [HOTSPOTS, "README.md"]) == {"tab-quality-hotspots"}
    assert pr_shots_views.read(Path("/nonexistent")) == {}


def test_the_demo_is_drawn_only_when_a_shown_sub_view_has_one() -> None:
    views = {"tab-stats-time-in-checks": pr_shots_views.SubView(("stats_checks_chart.py",))}

    def draw() -> dict[str, bytes]:
        msg = "the demo was drawn for nothing"
        raise AssertionError(msg)

    assert pr_shots_views.demo_pictures(views, ["tab-stats-time-in-checks"], draw) == {}


def test_a_new_sub_view_main_lacks_says_it_was_not_there_before() -> None:
    comparison = pr_shots.compare({"org": b"o"}, {"org": b"o", "tab-quality-complexity": b"c"})
    assert comparison.changed == ("tab-quality-complexity",)
    assert comparison.no_before == {"tab-quality-complexity"}
