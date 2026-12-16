"""A terminal-view PR waits for a person's likeness check (issue #1235).

On 16.12 the loop armed auto-merge on PR #1234, whose real shots of the
terminal view looked nothing like the demo, because green checks were all it
asked for. These tests run the merge pass against a fake GitHub: a PR that
changes the terminal view is held until a person labels it ``likeness:ok``,
merged with the label, loses the label on a new push, and a PR that touches
no such file is merged as before.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.merge import MergeService, MergeState
from dev_org.core.merge_pass import LIKENESS_LABEL, hold_for_likeness

if TYPE_CHECKING:
    import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"


class FakeGitHub:
    """Open PRs with their changed files and labels, and the calls made on them."""

    def __init__(self) -> None:
        self.prs: dict[str, dict[str, object]] = {}
        self.files: dict[str, list[str]] = {}
        self.calls: list[tuple[str, str]] = []

    def add(self, number: str, files: list[str], *, labels: tuple[str, ...] = (), head: str = "a1") -> None:
        self.prs[number] = {
            "number": number,
            "branch": f"devorg-t-GH-{number}-work",
            "author": "dev-org-app[bot]",
            "labels": list(labels),
            "head_sha": head,
            "review_present": True,
            "approvals": 1,
            "required_checks": True,
        }
        self.files[number] = files

    def list_open_prs(self) -> list[dict[str, object]]:
        return [dict(pr) for pr in self.prs.values()]

    def pr_files(self, *, pr: str) -> list[str]:
        return self.files[pr]

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.calls.append(("arm", pr))

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        self.calls.append(("unlabel", pr))
        current = self.prs[pr]["labels"]
        assert isinstance(current, list)
        self.prs[pr]["labels"] = [label for label in current if label not in labels]


def _pass(github: FakeGitHub, state_path: Path, events: list[tuple[str, dict[str, object]]]) -> str | None:
    """One merge pass with the likeness hold in front; the PR it armed, if any."""
    service = MergeService(gateway=github, state=MergeState(shadow_rounds=0))  # type: ignore[arg-type]
    snapshots = hold_for_likeness(
        github.list_open_prs(), github, lambda e, p: events.append((e, p)), state_path
    )
    before = len(github.calls)
    service.run_once(snapshots)
    armed = [pr for call, pr in github.calls[before:] if call == "arm"]
    return armed[0] if armed else None


def test_view_pr_without_label_is_held_once_and_next_pr_armed(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("10", ["src/dev_org/tui/app.py"])
    github.add("11", ["docs/design/tui-demo/shots/real/board.svg"])
    github.add("12", ["src/dev_org/core/board_loop.py"])
    events: list[tuple[str, dict[str, object]]] = []

    assert _pass(github, tmp_path / "likeness.json", events) == "12"
    del github.prs["12"]
    assert _pass(github, tmp_path / "likeness.json", events) is None

    waits = [payload["pr"] for event, payload in events if event == "merge.waits_for_likeness"]
    assert waits == ["10", "11"]  # written once each, not on every pass
    assert ("arm", "10") not in github.calls
    assert ("arm", "11") not in github.calls


def test_view_pr_with_label_is_merged(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("20", ["src/dev_org/tui/app.py"], labels=(LIKENESS_LABEL,))
    events: list[tuple[str, dict[str, object]]] = []

    assert _pass(github, tmp_path / "likeness.json", events) == "20"
    assert not [event for event, _ in events if event == "merge.waits_for_likeness"]


def test_push_after_label_takes_it_off_and_holds_the_pr(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("30", ["src/dev_org/tui/app.py"], labels=(LIKENESS_LABEL,), head="a1")
    github.add("31", ["README.md"])
    state = tmp_path / "likeness.json"
    events: list[tuple[str, dict[str, object]]] = []
    hold_for_likeness(github.list_open_prs(), github, lambda e, p: events.append((e, p)), state)

    github.prs["30"]["head_sha"] = "b2"  # a new push to the branch
    assert _pass(github, state, events) == "31"

    assert ("unlabel", "30") in github.calls
    assert LIKENESS_LABEL not in github.prs["30"]["labels"]  # type: ignore[operator]
    assert ("merge.likeness_withdrawn", {"pr": "30", "head_sha": "b2"}) in events
    assert ("merge.waits_for_likeness", {"pr": "30"}) in events
    assert ("arm", "30") not in github.calls


def test_armed_view_pr_losing_its_label_is_disarmed(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("40", ["src/dev_org/tui/app.py"], labels=(LIKENESS_LABEL,), head="a1")
    state = tmp_path / "likeness.json"
    hold_for_likeness(github.list_open_prs(), github, None, state)
    github.prs["40"].update(head_sha="b2", auto_merge_armed=True)

    held = hold_for_likeness(github.list_open_prs(), github, None, state)

    assert ("disarm", "40") in github.calls
    assert held[0]["auto_merge_armed"] is False


def test_pr_touching_no_view_file_merges_as_before(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("50", ["src/dev_org/core/merge.py", "tests/test_merge_gates.py"])
    events: list[tuple[str, dict[str, object]]] = []

    assert _pass(github, tmp_path / "likeness.json", events) == "50"
    assert events == []


def test_unreadable_diff_holds_the_pr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    github = FakeGitHub()
    github.add("60", [])

    def refuse(*, pr: str) -> list[str]:
        raise RuntimeError(pr)

    monkeypatch.setattr(github, "pr_files", refuse)
    held = hold_for_likeness(github.list_open_prs(), github, None, tmp_path / "likeness.json")
    assert held[0]["needs_human"] is True


def test_dev_org_never_adds_the_likeness_label() -> None:
    """Only a person adds likeness:ok: no source module passes it to a label-adding call."""
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if "add" not in name.lower() and "set" not in name.lower() and "label" not in name.lower():
                continue
            if "remove" in name.lower():
                continue
            text = ast.unparse(node)
            if LIKENESS_LABEL in text or "LIKENESS_LABEL" in text:
                offenders.append(f"{path.relative_to(SRC)}:{node.lineno}")
    assert offenders == []
