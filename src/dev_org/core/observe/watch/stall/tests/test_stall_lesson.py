"""A broken stall rule files one prio:1 lesson issue (issue #1678, epic #1605)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev_org.core.merge.gate import merge_pass
from dev_org.core.observe.watch.stall import lesson as stall_lesson
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.model.board.board import BoardIssue, pick, slice_reasons
from dev_org.model.slices.slice_parser import parse_slice


class FakeBoard:
    """An in-memory board with the lesson surface; it may be told to be unreachable."""

    def __init__(self, *, down: bool = False) -> None:
        self.issues: dict[str, dict[str, object]] = {}
        self.comments: list[tuple[str, str]] = []
        self.down = down

    def _check(self) -> None:
        if self.down:
            msg = "GitHub API unreachable: connection refused"
            raise RuntimeError(msg)

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        self._check()
        return [
            {"number": n, "title": i["title"]}
            for n, i in self.issues.items()
            if label in i["labels"]  # type: ignore[operator]
        ]

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        self._check()
        number = str(1700 + len(self.issues))
        self.issues[number] = {"title": title, "body": body, "labels": labels, "milestone": milestone}
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self._check()
        self.comments.append((external_id, body))


def _trace(path: Path, subject: str) -> Path:
    """A trace with records around a stall of the subject, and one unrelated record."""
    rows = [
        {"event_type": "merge.skipped", "payload": {"pr": subject, "reason": "PR #1187 is merging"}},
        {"event_type": "merge.skipped", "payload": {"pr": "PR #42"}},
        {"event_type": "flow.stalled", "payload": {"rule": "green-not-armed", "subject": subject}},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


STALL = {
    "rule": "green-not-armed",
    "subject": "PR #1597",
    "age_seconds": 600,
    "reason": "PR #1187 is merging",
}


def test_first_stall_files_one_prio_1_issue_with_facts_and_criterion(tmp_path: Path) -> None:
    board = FakeBoard()
    events: list[tuple[str, dict[str, object]]] = []
    trace = _trace(tmp_path / "follow.jsonl", "PR #1597")
    stall_lesson.file_lessons([STALL], board, lambda e, p: events.append((e, p)), trace)
    assert len(board.issues) == 1
    issue = next(iter(board.issues.values()))
    assert issue["labels"] == ("prio:1", "ready", "type:delivery")
    body = str(issue["body"])
    assert "`green-not-armed`" in body
    assert "PR #1597" in body
    assert "10 minutes" in body
    assert '"merge.skipped"' in body
    assert '"flow.stalled"' in body
    assert "PR #42" not in body
    assert "A test replays the trace excerpt" in body
    assert events == [
        ("flow.lesson_filed", {"rule": "green-not-armed", "subject": "PR #1597", "issue": "issue #1700"})
    ]


#: Every rule the stall watch can record: each time rule has a limit (a rule
#: without one fails in the watch itself), and the skip rule counts passes.
EVERY_RULE = sorted({*stall_watch.LIMITS, stall_watch.SKIPPED_AGAIN})

ROOT = Path(__file__).resolve().parents[7]


def _filed(rule: str, folder: Path) -> BoardIssue:
    """The lesson filed for a stall of the rule, as the loop reads it from the board."""
    board = FakeBoard()
    trace = _trace(folder / "follow.jsonl", "PR #1597")
    stall_lesson.file_lessons([{**STALL, "rule": rule}], board, lambda *_: None, trace)
    ((number, issue),) = board.issues.items()
    labels = frozenset(issue["labels"])  # type: ignore[call-overload]
    return BoardIssue(number, str(issue["title"]), labels=labels, body=str(issue["body"]))


@pytest.mark.parametrize("rule", EVERY_RULE)
def test_every_rules_lesson_names_existing_files_and_no_dependency(rule: str, tmp_path: Path) -> None:
    """A lesson for any rule lists files that exist, and says it depends on nothing."""
    body = _filed(rule, tmp_path).body
    files = parse_slice(body).expected_files
    assert files
    assert [path for path in files if not (ROOT / path).is_file()] == []
    assert body.endswith("\n## Depends on\n\n- nothing\n")


@pytest.mark.parametrize("rule", EVERY_RULE)
def test_every_rules_lesson_passes_the_loops_ready_check(rule: str, tmp_path: Path) -> None:
    """The filed lesson carries the ready labels, and the loop's own check and pick take it."""
    issue = _filed(rule, tmp_path)
    assert issue.labels == {"prio:1", "ready", "type:delivery"}
    assert slice_reasons(issue, [issue]) == []
    assert pick([issue]) == issue


def test_a_rule_with_no_known_files_waits_for_the_operator(tmp_path: Path) -> None:
    """Without known files the lesson asks for a person, says why, and the loop leaves it."""
    issue = _filed("a-new-rule", tmp_path)
    assert issue.labels == {"prio:1", "needs:human", "type:delivery"}
    assert "Unknown: dev-org knows no files for the stall rule `a-new-rule`" in issue.body
    assert parse_slice(issue.body).expected_files == ()
    assert pick([issue]) is None


def test_later_stall_comments_on_open_lesson_even_after_a_restart(tmp_path: Path) -> None:
    """The open lesson is read from the board, so a fresh call (a restarted loop) still finds it."""
    board = FakeBoard()
    trace = _trace(tmp_path / "follow.jsonl", "PR #1610")
    stall_lesson.file_lessons([STALL], board, lambda *_: None, trace)
    # a new call holds no memory of the first: only the board knows the lesson
    later = {**STALL, "subject": "PR #1610", "age_seconds": 900}
    events: list[tuple[str, dict[str, object]]] = []
    stall_lesson.file_lessons([later], board, lambda e, p: events.append((e, p)), trace)
    assert len(board.issues) == 1
    assert len(board.comments) == 1
    number, comment = board.comments[0]
    assert number == "1700"
    assert "PR #1610" in comment
    assert '"flow.stalled"' in comment
    assert events[0][0] == "flow.lesson_commented"


def test_two_stalls_of_one_rule_in_one_pass_file_one_issue(tmp_path: Path) -> None:
    board = FakeBoard()
    stalls = [STALL, {**STALL, "subject": "PR #1598"}]
    stall_lesson.file_lessons(stalls, board, lambda *_: None, tmp_path / "missing.jsonl")
    assert len(board.issues) == 1
    assert len(board.comments) == 1


class ReturnsBoard(FakeBoard):
    """The in-memory board that can also close a lesson and open it again."""

    def __init__(self) -> None:
        super().__init__()
        self.closed: dict[str, dict[str, object]] = {}
        self.fixes: list[str] = []

    def close_all(self, fix: str) -> None:
        """A merged pull request closes every open lesson."""
        at = datetime.now(UTC).isoformat()
        self.closed |= {n: {**issue, "closed_at": at} for n, issue in self.issues.items()}
        self.issues = {}
        self.fixes.append(fix)

    def closed_issues_labelled(self, label: str, since: datetime) -> list[dict[str, object]]:
        del label, since
        return [{"number": n, **issue} for n, issue in self.closed.items()]

    def issue_comments(self, external_id: str) -> list[str]:
        return [body for number, body in self.comments if number == external_id]

    def closing_pulls(self, external_id: str) -> list[str]:
        del external_id
        return self.fixes

    def remove_issue_label(self, external_id: str, label: str) -> None:
        issue = self.closed[external_id]
        issue["labels"] = tuple(kept for kept in issue["labels"] if kept != label)  # type: ignore[attr-defined]

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        assert fields == {"state": "open"}
        self.issues[external_id] = self.closed.pop(external_id)


def test_a_rule_that_breaks_again_reopens_its_closed_lesson(tmp_path: Path) -> None:
    """Issue #4481: one rule keeps one issue, and its third return takes it out of the queue."""
    board, events, ready = ReturnsBoard(), list[str](), list[bool]()
    trace = _trace(tmp_path / "follow.jsonl", "PR #1597")
    for fix in ("PR #1: fix: Try", "PR #2: fix: Try", "PR #3: fix: Try", ""):
        stall_lesson.file_lessons([STALL, STALL], board, lambda e, _p: events.append(e), trace)
        assert list(board.issues) == ["1700"]
        ready.append("ready" in board.issues["1700"]["labels"])  # type: ignore[operator]
        if fix:
            board.close_all(fix)
    back = ["flow.lesson_reopened", "flow.lesson_commented"]
    assert events == ["flow.lesson_filed", "flow.lesson_commented", *back, *back, *back]
    assert ready == [True, True, True, False]
    assert "PR #1: fix: Try" in board.comments[-2][1]
    assert '"flow.stalled"' in board.comments[-2][1]


def test_another_rules_closed_lesson_stays_closed(tmp_path: Path) -> None:
    board = ReturnsBoard()
    stall_lesson.file_lessons([STALL], board, lambda *_: None, tmp_path / "missing.jsonl")
    board.close_all("PR #1: fix: Try")
    other = {**STALL, "rule": "red-ready-pr"}
    stall_lesson.file_lessons([other], board, lambda *_: None, tmp_path / "missing.jsonl")
    assert [issue["title"] for issue in board.issues.values()] == ["Lesson: stall rule red-ready-pr broke"]
    assert list(board.closed) == ["1700"]


def test_unreachable_github_records_lesson_failed(tmp_path: Path) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    stall_lesson.file_lessons(
        [STALL], FakeBoard(down=True), lambda e, p: events.append((e, p)), tmp_path / "t"
    )
    assert [e for e, _ in events] == ["flow.lesson_failed"]
    assert "unreachable" in str(events[0][1]["error"])


def test_merge_pass_files_lesson_and_is_never_stopped_by_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the real merge hook a stall files a lesson; with GitHub down the pass still answers."""
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "s.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path))
    # a red PR that was already pending for 20 minutes stalls on this pass
    stall_watch.tend(
        [stall_watch.Broken(stall_watch.RED_NOT_HANDED_BACK, "PR #9")], _past(), "r", lambda *_: None
    )
    events: list[str] = []
    down = FakeBoard(down=True)
    reason = stall_watch.watched_pass(
        [{"number": 9, "checks": "FAILURE"}],
        down,
        lambda _s: SimpleNamespace(reason="nothing to merge"),
        lambda e, _p: events.append(e),
    )
    assert reason.startswith("nothing to merge")
    assert "flow.stalled" in events
    assert "flow.lesson_failed" in events

    (tmp_path / "s.json").unlink()
    stall_watch.tend(
        [stall_watch.Broken(stall_watch.RED_NOT_HANDED_BACK, "PR #9")], _past(), "r", lambda *_: None
    )
    up = FakeBoard()
    stall_watch.watched_pass(
        [{"number": 9, "checks": "FAILURE"}], up, lambda _s: SimpleNamespace(reason="nothing to merge"), None
    )
    assert [i["title"] for i in up.issues.values()] == ["Lesson: stall rule red-not-handed-back broke"]


def _past() -> datetime:
    return datetime.now(UTC) - timedelta(minutes=30)
