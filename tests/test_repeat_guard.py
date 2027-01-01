"""A step with the same outcome three times stops and says so (t-GH-1957)."""

from __future__ import annotations

import json

from dev_org.core.board.loop.repeat_guard import Attempt, RepeatGuard, attempt_from_record

#: Records copied from the trace of 18-19 December, five of each run.
_WORKSPACE = "/home/roy/.local/state/dev-org/work/devorg/726-follow-is-log"
_TRACE = "\n".join(
    [
        *[
            json.dumps(
                {
                    "event_type": "merge.conflict_returned",
                    "occurred_at": f"2026-12-18T16:{39 + n}:11+00:00",
                    "payload": {"pr": "1633", "step": "engine", "hunks": ["src/dev_org/core/merge.py"]},
                }
            )
            for n in range(5)
        ],
        *[
            json.dumps(
                {
                    "event_type": "loop.merge_failed",
                    "occurred_at": f"2026-12-18T03:{49 + n}:42+00:00",
                    "payload": {
                        "error": f"[Errno 39] Directory not empty: '/tmp/dev-org-conflict-hunks-{suffix}'"
                    },
                }
            )
            for n, suffix in enumerate(["vgswthps", "_5b66gk5", "q1w2e3r4", "zz9y8x7w", "a1b2c3d4"])
        ],
        *[
            json.dumps(
                {
                    "event_type": "work.keep_failed",
                    "occurred_at": f"2026-12-19T10:{45 + n}:04+00:00",
                    "payload": {
                        "issue": "726",
                        "workspace": _WORKSPACE,
                        "reason": f"git status failed in {_WORKSPACE}",
                    },
                }
            )
            for n in range(5)
        ],
        json.dumps({"event_type": "loop.picked", "payload": {"issue": "726"}}),
    ]
)


class _Board:
    def __init__(self) -> None:
        self.filed: list[tuple[str, str, tuple[str, ...]]] = []

    def open_issue_titled(self, mark: str) -> str | None:
        for n, (title, _body, _labels) in enumerate(self.filed, start=1):
            if title.startswith(mark):
                return str(n)
        return None

    def file_repeat_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        self.filed.append((title, body, labels))
        return str(len(self.filed))


def _guard() -> tuple[RepeatGuard, _Board, list[tuple[str, dict[str, object]]]]:
    board = _Board()
    events: list[tuple[str, dict[str, object]]] = []
    guard = RepeatGuard(board, lambda kind, payload: events.append((kind, payload)))
    return guard, board, events


def test_the_19_dec_repeats_stop_at_three() -> None:
    guard, board, events = _guard()
    records = [json.loads(line) for line in _TRACE.splitlines()]
    stops = guard.replay(records)
    assert [(s.step, s.subject, s.count) for s in stops] == [
        ("merge.conflict_returned", "pr:1633", 3),
        ("loop.merge_failed", "step:loop.merge_failed", 3),
        ("work.keep_failed", f"workspace:{_WORKSPACE}", 3),
    ]
    stopped = [payload for kind, payload in events if kind == "repeat.stopped"]
    assert len(stopped) == 3
    assert {"step", "subject", "outcome", "count"} <= set(stopped[0])
    assert stopped[0]["outcome"] == "src/dev_org/core/merge.py"
    assert len(board.filed) == 3
    assert all("prio:1" in labels for _t, _b, labels in board.filed)


def test_a_new_head_lets_the_step_run_again() -> None:
    guard, _board, events = _guard()
    for _ in range(3):
        guard.record(Attempt("merge.conflict_returned", "pr:1633", "merge.py", "aaa"))
    assert not guard.allowed("merge.conflict_returned", "pr:1633", "aaa")
    assert guard.allowed("merge.conflict_returned", "pr:1633", "bbb")
    assert events[-1][0] == "repeat.released"
    assert guard.record(Attempt("merge.conflict_returned", "pr:1633", "merge.py", "bbb")) is None


def test_a_second_stop_on_the_same_subject_reuses_the_open_issue() -> None:
    guard, board, _events = _guard()
    for state in ("aaa", "bbb"):
        guard.allowed("work.keep_failed", "workspace:/w", state)
        for _ in range(3):
            stop = guard.record(Attempt("work.keep_failed", "workspace:/w", "git failed", state))
    assert stop is not None
    assert stop.issue == "1"
    assert len(board.filed) == 1


def test_a_different_outcome_starts_the_count_again() -> None:
    guard, _board, _events = _guard()
    guard.record(Attempt("loop.refused", "issue:1", "a"))
    guard.record(Attempt("loop.refused", "issue:1", "a"))
    assert guard.record(Attempt("loop.refused", "issue:1", "b")) is None
    assert guard.allowed("loop.refused", "issue:1")


def test_a_record_of_no_failed_step_is_not_counted() -> None:
    assert attempt_from_record({"event_type": "loop.picked", "payload": {}}) is None
