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

from dev_org.adapters.gateway.github_sent_back import sent_back_source
from dev_org.core.merge.gate.likeness_refusal import REFUSED_LABEL
from dev_org.core.merge.gate.merge_pass import LIKENESS_LABEL, hold_for_likeness
from dev_org.core.merge.steps.merge import MergeService, MergeState
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.sent_back import LIKENESS_EVENT

if TYPE_CHECKING:
    import pytest

SRC = Path(__file__).resolve().parents[7] / "src" / "dev_org"


class FakeGitHub:
    """Open PRs with their changed files and labels, and the calls made on them."""

    def __init__(self) -> None:
        self.prs: dict[str, dict[str, object]] = {}
        self.files: dict[str, list[str]] = {}
        self.patches: dict[str, dict[str, str]] = {}
        self.calls: list[tuple[str, str]] = []
        self.comments: dict[str, list[str]] = {}
        self.issue_labels: dict[str, tuple[str, ...]] = {}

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

    def pr_file_changes(self, *, pr: str) -> list[dict[str, str]]:
        patches = self.patches.get(pr, {})
        return [
            {
                "filename": name,
                "status": "modified",
                "patch": patches.get(name, f"@@ -1 +1 @@\n+{name}"),
                "sha": "",
            }
            for name in self.files[pr]
        ]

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

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(external_id, []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.setdefault(external_id, []).append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.calls.append((f"label {label}", external_id))

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return []

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "labels": list(self.issue_labels.get(external_id, ()))}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        if fields.get("state") == "closed":
            self.calls.append(("close", external_id))
            self.prs.pop(external_id, None)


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
    github.add("10", ["src/dev_org/entries/tui/app.py"])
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
    github.add("20", ["src/dev_org/entries/tui/app.py"], labels=(LIKENESS_LABEL,))
    events: list[tuple[str, dict[str, object]]] = []

    assert _pass(github, tmp_path / "likeness.json", events) == "20"
    assert not [event for event, _ in events if event == "merge.waits_for_likeness"]


def test_push_after_label_takes_it_off_and_holds_the_pr(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("30", ["src/dev_org/entries/tui/app.py"], labels=(LIKENESS_LABEL,), head="a1")
    github.add("31", ["README.md"])
    state = tmp_path / "likeness.json"
    events: list[tuple[str, dict[str, object]]] = []
    hold_for_likeness(github.list_open_prs(), github, lambda e, p: events.append((e, p)), state)

    github.prs["30"]["head_sha"] = "b2"  # a new push to the branch that changes the screen file
    github.patches["30"] = {"src/dev_org/entries/tui/app.py": "@@ -1 +1 @@\n+a different screen"}
    assert _pass(github, state, events) == "31"

    assert ("unlabel", "30") in github.calls
    assert LIKENESS_LABEL not in github.prs["30"]["labels"]  # type: ignore[operator]
    assert ("merge.likeness_withdrawn", {"pr": "30", "head_sha": "b2"}) in events
    assert ("merge.waits_for_likeness", {"pr": "30", "file": "src/dev_org/entries/tui/app.py"}) in events
    assert ("arm", "30") not in github.calls


def test_armed_view_pr_losing_its_label_is_disarmed(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add("40", ["src/dev_org/entries/tui/app.py"], labels=(LIKENESS_LABEL,), head="a1")
    state = tmp_path / "likeness.json"
    hold_for_likeness(github.list_open_prs(), github, None, state)
    github.prs["40"].update(head_sha="b2", auto_merge_armed=True)

    github.files["40"] = [
        "src/dev_org/entries/tui/app.py",
        "src/dev_org/entries/tui/board.py",
    ]  # the push adds a screen file

    held = hold_for_likeness(github.list_open_prs(), github, None, state)

    assert ("disarm", "40") in github.calls
    assert held[0]["auto_merge_armed"] is False


def test_rebase_that_only_brings_in_main_keeps_the_label(tmp_path: Path) -> None:
    """Issue #1260: a rebase whose own view diff is unchanged keeps likeness:ok."""
    shot = "docs/design/tui-demo/shots/real/board.svg"
    github = FakeGitHub()
    github.add("70", ["src/dev_org/entries/tui/app.py", shot], labels=(LIKENESS_LABEL,), head="a1")
    github.patches["70"] = {"src/dev_org/entries/tui/app.py": "@@ -10,2 +10,3 @@ def view\n+row"}
    state = tmp_path / "likeness.json"
    events: list[tuple[str, dict[str, object]]] = []
    hold_for_likeness(github.list_open_prs(), github, lambda e, p: events.append((e, p)), state)

    # The loop rebases onto main: a test file from main comes along, and the
    # same change to the view now sits lower in the file.
    github.prs["70"]["head_sha"] = "b2"
    github.patches["70"] = {"src/dev_org/entries/tui/app.py": "@@ -14,2 +14,3 @@ def view\n+row"}
    assert _pass(github, state, events) == "70"

    assert ("unlabel", "70") not in github.calls
    assert LIKENESS_LABEL in github.prs["70"]["labels"]  # type: ignore[operator]
    assert ("merge.likeness_kept_on_rebase", {"pr": "70", "from_sha": "a1", "to_sha": "b2"}) in events
    assert not [
        event for event, _ in events if event in {"merge.likeness_withdrawn", "merge.waits_for_likeness"}
    ]


def test_push_changing_a_screenshot_takes_the_label_off(tmp_path: Path) -> None:
    shot = "docs/design/tui-demo/shots/real/board.png"
    github = FakeGitHub()
    github.add("80", ["src/dev_org/entries/tui/app.py", shot], labels=(LIKENESS_LABEL,), head="a1")
    github.patches["80"] = {shot: ""}  # a binary screenshot: no patch, named by its blob
    state = tmp_path / "likeness.json"
    events: list[tuple[str, dict[str, object]]] = []
    original = github.pr_file_changes

    def with_blob(*, pr: str) -> list[dict[str, str]]:
        changes = original(pr=pr)
        for change in changes:
            if change["filename"] == shot:
                change["sha"] = str(github.prs[pr]["head_sha"])  # the shot's content follows the push
        return changes

    github.pr_file_changes = with_blob  # type: ignore[method-assign]
    hold_for_likeness(github.list_open_prs(), github, lambda e, p: events.append((e, p)), state)

    github.prs["80"]["head_sha"] = "b2"
    assert _pass(github, state, events) is None

    assert ("unlabel", "80") in github.calls
    assert ("merge.likeness_withdrawn", {"pr": "80", "head_sha": "b2"}) in events
    assert not [event for event, _ in events if event == "merge.likeness_kept_on_rebase"]


def test_unreadable_diff_after_a_push_takes_the_label_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    github = FakeGitHub()
    github.add("90", ["src/dev_org/entries/tui/app.py"], labels=(LIKENESS_LABEL,), head="a1")
    state = tmp_path / "likeness.json"
    hold_for_likeness(github.list_open_prs(), github, None, state)

    def refuse(*, pr: str) -> list[dict[str, str]]:
        raise RuntimeError(pr)

    monkeypatch.setattr(github, "pr_file_changes", refuse)
    github.prs["90"]["head_sha"] = "b2"
    held = hold_for_likeness(github.list_open_prs(), github, None, state)

    assert ("unlabel", "90") in github.calls
    assert held[0]["needs_human"] is True


def test_pr_touching_no_view_file_merges_as_before(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.add(
        "50", ["src/dev_org/core/merge.py", "src/dev_org/core/merge/steps/merge/tests/test_merge_gates.py"]
    )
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
        if "tests" in path.relative_to(SRC).parts:
            continue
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


def _refused_view_pr(github: FakeGitHub) -> None:
    """PR #100 of issue #99 changes the view; a person marked it not alike, with a comment."""
    github.add("100", ["src/dev_org/entries/tui/stats.py"], labels=(REFUSED_LABEL,), head="a1")
    github.prs["100"]["branch"] = "devorg/99-ratchet-view"
    github.comments["100"] = ["The demo draws the Ratchet view as a chart, not a table."]


def test_likeness_no_hands_the_pr_back_with_the_persons_comment(tmp_path: Path) -> None:
    """Issue #2191: ``likeness:no`` sends the PR back to its delivery, as a failed check does."""
    github = FakeGitHub()
    _refused_view_pr(github)
    events: list[tuple[str, dict[str, object]]] = []

    assert _pass(github, tmp_path / "likeness.json", events) is None
    assert _pass(github, tmp_path / "likeness.json", events) is None  # sent back once, still held

    comment = "The demo draws the Ratchet view as a chart, not a table."
    assert [p for e, p in events if e == "merge.likeness_refused"] == [{"pr": "100", "comment": comment}]
    assert ("label ready", "GH-99") in github.calls
    board = BoardIssue(external_id="GH-99", title="Ratchet view", has_open_pr=True)
    sent = sent_back_source(lambda: github)(board)
    assert sent is not None
    assert sent.event == LIKENESS_EVENT
    assert sent.pr == "100"
    assert comment in sent.review.body
    assert ("arm", "100") not in github.calls


def test_push_after_likeness_no_takes_it_off_and_waits_for_a_new_check(tmp_path: Path) -> None:
    """Issue #2191: the delivery's next push lifts ``likeness:no``; the PR waits for a person again."""
    github = FakeGitHub()
    _refused_view_pr(github)
    state = tmp_path / "likeness.json"
    events: list[tuple[str, dict[str, object]]] = []
    _pass(github, state, events)

    github.prs["100"]["head_sha"] = "b2"  # the delivery answered with a new push
    assert _pass(github, state, events) is None

    assert ("unlabel", "100") in github.calls
    assert REFUSED_LABEL not in github.prs["100"]["labels"]  # type: ignore[operator]
    assert ("merge.likeness_refusal_lifted", {"pr": "100", "head_sha": "b2"}) in events
    assert ("merge.waits_for_likeness", {"pr": "100", "file": "src/dev_org/entries/tui/stats.py"}) in events
    board = BoardIssue(external_id="GH-99", title="Ratchet view", has_open_pr=True)
    assert sent_back_source(lambda: github)(board) is None


def _refuse_again(github: FakeGitHub, head: str, comment: str) -> None:
    """The delivery pushed ``head``; a person refused the new view too, with ``comment``."""
    github.prs["100"]["head_sha"] = head
    github.prs["100"]["labels"] = [REFUSED_LABEL]
    github.comments["100"].append(comment)


def test_second_likeness_refusal_closes_the_pr_and_keeps_its_branch(tmp_path: Path) -> None:
    """Issue #2304: a PR refused twice is closed, its issue held for a split, its branch kept."""
    github = FakeGitHub()
    _refused_view_pr(github)
    state = tmp_path / "likeness.json"
    events: list[tuple[str, dict[str, object]]] = []
    _pass(github, state, events)
    github.prs["100"]["head_sha"] = "b2"
    _pass(github, state, events)  # the push lifts the first refusal
    _refuse_again(github, "b2", "Still a table: the demo shows bars per module.")

    assert _pass(github, state, events) is None

    assert ("close", "100") in github.calls
    assert ("label needs:split", "GH-99") in github.calls
    assert "100" not in github.prs  # no longer open, so its files hold nothing
    assert not any(call == "delete branch" for call, _ in github.calls)
    reason = "it was refused in the likeness check 2 times."
    assert ("merge.likeness_let_go", {"pr": "100", "issue": "99", "reason": reason}) in events
    assert reason in github.comments["100"][-1]
    assert github.comments["GH-99"] == [github.comments["100"][-1]]


def test_closing_comment_quotes_every_refusals_advice(tmp_path: Path) -> None:
    """Issue #2304: the closing comment repeats each refusal's words, for the parts of the split."""
    github = FakeGitHub()
    _refused_view_pr(github)
    state = tmp_path / "likeness.json"
    _pass(github, state, [])
    github.prs["100"]["head_sha"] = "b2"
    _pass(github, state, [])
    _refuse_again(github, "b2", "Still a table: the demo shows bars per module.")
    _pass(github, state, [])

    closing = github.comments["100"][-1]
    assert "> The demo draws the Ratchet view as a chart, not a table." in closing
    assert "> Still a table: the demo shows bars per module." in closing
    assert closing.index("Refusal 1:") < closing.index("Refusal 2:")


def test_refused_pr_whose_issue_needs_a_split_is_closed(tmp_path: Path) -> None:
    """Issue #2304: a refused PR whose issue waits for a split is let go; nothing would redraw it."""
    github = FakeGitHub()
    _refused_view_pr(github)
    state = tmp_path / "likeness.json"
    events: list[tuple[str, dict[str, object]]] = []
    _pass(github, state, events)  # first refusal: sent back as before
    assert ("close", "100") not in github.calls

    github.issue_labels["GH-99"] = ("needs:split",)
    assert _pass(github, state, events) is None

    assert ("close", "100") in github.calls
    closing = github.comments["100"][-1]
    assert "`needs:split`" in closing
    assert "> The demo draws the Ratchet view as a chart, not a table." in closing
