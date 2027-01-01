"""Only a change that draws a screen waits for the likeness check (issue #1457).

On 17 Dec PR #1446 (only a test under the view's folder) and PR #1455 (only
the view's ``SPEC.md``) sat held for the likeness check, though neither
changed a screen. These tests run the merge pass against the fake GitHub of
the likeness gate's tests: a file that draws or records a screen holds the
PR, and the pass message names it; the view's tests and documents do not.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.merge.gate.merge_pass import WAITS_TEXT, draws_screen, hold_for_likeness, waiting_text
from dev_org.core.merge.steps.merge import MergeService, MergeState
from dev_org.core.merge.steps.merge.tests.test_likeness_gate import FakeGitHub, _pass

if TYPE_CHECKING:
    from pathlib import Path

NOT_DRAWING = [
    "src/dev_org/entries/tui/tests/test_stats_charts.py",
    "src/dev_org/entries/tui/tests/real_trace_fixture.py",
    "src/dev_org/entries/tui/SPEC.md",
    "src/dev_org/entries/tui/AGENTS.md",
    "src/dev_org/entries/tui/module.toml",
    "src/dev_org/entries/tui/contracts/view.md",
]

DRAWING = [
    "src/dev_org/entries/tui/app.py",
    "src/dev_org/entries/tui/stats/charts.py",
]

SHOTS = [
    "tests/snapshots/top/board-120.txt",
    "src/dev_org/entries/tui/tests/snapshots/top/board-120.txt",
    "docs/design/tui-demo/shots/real/board.svg",
]


@pytest.mark.parametrize("path", NOT_DRAWING)
def test_view_tests_and_documents_draw_no_screen(path: str) -> None:
    assert not draws_screen(path)


@pytest.mark.parametrize("path", DRAWING + SHOTS)
def test_view_code_and_recorded_screens_draw_a_screen(path: str) -> None:
    assert draws_screen(path)


def test_pr_changing_only_view_tests_and_documents_is_not_held(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add(
        "1446",
        ["src/dev_org/entries/tui/tests/test_stats_charts.py", "src/dev_org/entries/commands/needs.py"],
    )
    github.add("1455", NOT_DRAWING[2:])  # SPEC.md, AGENTS.md, module.toml and a contract
    events: list[tuple[str, dict[str, object]]] = []

    assert _pass(github, tmp_path / "likeness.json", events) == "1446"
    del github.prs["1446"]
    assert _pass(github, tmp_path / "likeness.json", events) == "1455"
    assert not [event for event, _ in events if event == "merge.waits_for_likeness"]


def test_pr_changing_view_code_is_held(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("20", ["src/dev_org/entries/tui/SPEC.md", "src/dev_org/entries/tui/app.py"])
    events: list[tuple[str, dict[str, object]]] = []

    assert _pass(github, tmp_path / "likeness.json", events) is None
    assert ("merge.waits_for_likeness", {"pr": "20", "file": "src/dev_org/entries/tui/app.py"}) in events


@pytest.mark.parametrize("shot", SHOTS[:2])
def test_pr_changing_only_a_recorded_screen_is_held(tmp_path: Path, shot: str) -> None:
    github = FakeGitHub()
    github.add("30", ["src/dev_org/entries/tui/tests/test_real_view_walk.py", shot])
    events: list[tuple[str, dict[str, object]]] = []

    assert _pass(github, tmp_path / "likeness.json", events) is None
    assert ("merge.waits_for_likeness", {"pr": "30", "file": shot}) in events
    assert ("arm", "30") not in github.calls


def test_pass_message_names_the_drawing_file_of_a_held_pr(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("40", ["src/dev_org/entries/tui/AGENTS.md", "src/dev_org/entries/tui/board.py"])
    github.add("41", ["src/dev_org/entries/tui/SPEC.md"])
    shaped = hold_for_likeness(github.list_open_prs(), github, None, tmp_path / "likeness.json")
    decision = MergeService(gateway=github, state=MergeState(shadow_rounds=0)).run_once(shaped)  # type: ignore[arg-type]

    message = waiting_text(decision.reason, shaped)

    assert WAITS_TEXT == "waits for the likeness check"
    assert "PR #40 waits for the likeness check (src/dev_org/entries/tui/board.py)" in message
    assert "PR #41" not in message.split(decision.reason, 1)[1]
