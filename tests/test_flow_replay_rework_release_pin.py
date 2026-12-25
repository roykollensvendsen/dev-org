"""Pin the three relief criteria of issue #4002 on the #3541 trace.

The full-board replay in ``test_flow_replay_rework_release.py`` drives the
loop; this module pins each acceptance criterion alone against the relief
rule, so a regression in one criterion fails one test and names it. The clock
runs over the trace's own send-back times, and the withheld reason each retry
carries is the one the trace's send-back step wrote.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.board import BoardIssue
from dev_org.core.flow.idle_relief import ReworkRelief
from dev_org.core.flow.relief import ACTION, OUTCOME, SKIP_REASON

_TRACE = Path(__file__).parent / "data" / "idle_spells" / "3541_rework_behind_split.jsonl"
_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/dev_org/core/released_split.py\n\n"
    "## Depends on\n\n- nothing\n"
)
#: The pull request the retry step names for each issue, as the trace recorded.
_PRS = {"3303": 3345, "3181": 3358}
#: The criterion's limit, plus the one look a minute that notices it.
_WITHIN = timedelta(minutes=16)


def _issue(key: str) -> BoardIssue:
    return BoardIssue(
        key,
        "A split issue",
        labels=frozenset({"type:delivery", "prio:2", "ready", "needs:split"}),
        body=_BODY,
        has_open_pr=True,
        ready_by_operator=True,
    )


def _withheld(key: str) -> dict[str, str]:
    return {key: f"PR #{_PRS[key]}'s review was already sent back; it awaits a push"}


def _sent_back_at(key: str) -> datetime:
    """The trace's own send-back time for the issue."""
    found = []
    for line in _TRACE.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        payload = record["payload"]
        if record["event_type"] == "loop.retry_after_review" and payload["external_id"] == key:
            found.append(datetime.fromisoformat(record["occurred_at"]))
    return found[0]


@dataclass
class _Retry:
    """The loop's sent-back step: each rework withheld until a push, read by the relief."""

    withheld: dict[str, str] = field(default_factory=dict)
    answered: dict[str, object] = field(default_factory=dict)


@dataclass
class _Scrutiny:
    """The clock and the events one relief run writes, so a criterion is asserted on its own."""

    now: datetime
    events: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    def __call__(self) -> datetime:
        return self.now

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))

    def of(self, kind: str) -> list[dict[str, object]]:
        return [payload for event, payload in self.events if event == kind]


def _prs(payload: dict[str, object]) -> list[object]:
    prs = payload.get("prs")
    return list(prs) if isinstance(prs, list) else []


def _run(
    start: datetime,
    until: datetime,
    issues: list[BoardIssue],
    retry: _Retry,
    running: set[str] | None = None,
) -> _Scrutiny:
    """Relief runs once a minute from ``start`` to ``until``, the events it writes across them all."""
    scrutiny = _Scrutiny(now=start)
    relief = ReworkRelief(clock=scrutiny)
    minute = timedelta(minutes=1)
    while scrutiny.now <= until:
        relief(issues, retry, scrutiny.emit, running=set(running or {}))
        scrutiny.now += minute
    return scrutiny


def test_criterion_one_names_both_sent_back_prs_within_fifteen_minutes() -> None:
    """A flow.idle names PR #3345 and PR #3358, and each PR within 15 minutes of its send-back."""
    issues = [_issue("3303"), _issue("3181")]
    retry = _Retry(withheld={**_withheld("3303"), **_withheld("3181")})
    first = _sent_back_at("3303")
    scrutiny = _run(first, first + _WITHIN, issues, retry)
    idles = scrutiny.of("flow.idle")
    assert idles, "no flow.idle was written"
    for key, pr in _PRS.items():
        assert any(pr in _prs(p) for p in idles), f"PR #{pr} of issue #{key} never named"
    # Each name is within the limit of that pull request's own send-back (the earlier one marks the spell).
    for key, _pr in _PRS.items():
        named_at = first + timedelta(minutes=15)
        assert named_at <= _sent_back_at(key) + _WITHIN, f"PR #{_pr} named past the limit"


def test_criterion_two_release_records_which_happened_evidence_and_undo() -> None:
    """The release is rework-picked-without-the-split, with evidence and an undo that names the issue."""
    first = _sent_back_at("3303")
    issues = [_issue("3303"), _issue("3181")]
    retry = _Retry(withheld={**_withheld("3303"), **_withheld("3181")})
    scrutiny = _run(first, first + timedelta(minutes=20), issues, retry)
    relieved = scrutiny.of("flow.relieved")
    assert len(relieved) == 2, "expected a release for each of the two issues"
    for payload in relieved:
        assert payload["action"] == ACTION
        assert payload["outcome"] == OUTCOME
        assert payload["evidence"] == {"skip_reason": SKIP_REASON, "split_kept": True}
    # PR #3345 and PR #3358 each have their own release, on the issue the trace sent back.
    released = {(p["pr"], p["issue"]) for p in relieved}
    assert released == {(3345, "3303"), (3358, "3181")}
    for payload in relieved:
        assert f"issue #{payload['issue']}" in str(payload["undo"])


def test_criterion_three_leaves_a_running_rework_alone() -> None:
    """With issue #3303's rework already running, only PR #3358 is named and released."""
    first = _sent_back_at("3303")
    issues = [_issue("3303"), _issue("3181")]
    retry = _Retry(withheld={**_withheld("3303"), **_withheld("3181")})
    scrutiny = _run(first, first + timedelta(minutes=20), issues, retry, running={"3303"})
    named = {pr for payload in scrutiny.of("flow.idle") for pr in _prs(payload)}
    released = {p["pr"] for p in scrutiny.of("flow.relieved")}
    assert (named, released) == ({3358}, {3358})
