"""The sentence for what dev-org does next with a delivery, state by state (issue #2646)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.views.views import needs
from dev_org.core.observe.views.views.needs import _NEXT_BY_STATE, _next_row
from dev_org.core.observe.views.views.needs_facts import _Facts

_ISSUE = 7
_LIMIT = 10
_ANSWER = "nothing until you answer"
_APPROVE = "nothing until you approve"
_SET_ASIDE = "set aside: nothing more starts"
_ENDED = "nothing: the delivery has ended"
_RESUMES = "attempt 3 when the loop resumes"


def _record(event_type: str, issue: int | None = _ISSUE, **payload: object) -> LogRecord:
    return LogRecord(
        schema="dev-org.event.v1",
        seq=None,
        event_id="e-1",
        event_type=event_type,
        occurred_at="2026-12-22T10:00:00+00:00",
        recorded_at=None,
        project="p",
        issue=issue,
        attempt=2,
        source="loop",
        claimed=(),
        causation_id=None,
        payload=payload,
        ids={},
        word="",
        text="",
        details=(),
    )


def _facts(state: str, **changed: Any) -> _Facts:
    """A delivery in its second of three attempts, with nothing else said about it."""
    known: dict[str, Any] = {
        "need_kind": None,
        "started": None,
        "finished": None,
        "open_ask": None,
        "current_attempt": 2,
        "failures": 1,
        "of_limit": 3,
        "pr_number": None,
        "protected": False,
        "engine_done": False,
        "pause": None,
        "loop_stopped": False,
    }
    return _Facts(state=state, **{**known, **changed})


_PAUSE = _record("loop.paused", None, reason="no_credit")
_RETRY = _record("delivery.finished", next="attempt 3 at 14:00")
_AFTER_NINE = _record("delivery.finished", next="attempt 3 when #9 merges")
_SILENT = _record("delivery.finished")


@pytest.mark.parametrize(
    ("state", "changed", "sentence"),
    [
        ("running", {}, "engine turn, then local checks"),
        ("running", {"engine_done": True}, "local checks, then push"),
        ("running", {"loop_stopped": True}, "runs on after the stop; no merge"),
        ("running", {"loop_stopped": True, "engine_done": True}, "runs on after the stop; no merge"),
        ("quiet", {}, "wait for a sign of life"),
        ("checking", {}, "checks, then merge"),
        ("checking", {"protected": True}, "checks, then your approval"),
        ("checking", {"pr_number": 12}, "checks on PR #12, then merge"),
        ("checking", {"pr_number": 12, "protected": True}, "checks on PR #12, then your approval"),
        ("checking", {"pr_number": 12, "loop_stopped": True}, "no merge until dev-org start"),
        ("needs you", {"need_kind": "question"}, _ANSWER),
        ("needs you", {"need_kind": "approval"}, _APPROVE),
        ("needs you", {"need_kind": "split"}, _APPROVE),
        ("needs you", {"need_kind": "stopped"}, _SET_ASIDE),
        ("needs you", {"need_kind": "another kind"}, "unknown"),
        ("partial", {}, _APPROVE),
        ("partial", {"need_kind": "split"}, _APPROVE),
        ("failed", {}, "attempt 3 follows, 1 of 3 failed"),
        ("failed", {"current_attempt": None}, "attempt 2 follows, 1 of 3 failed"),
        ("waiting", {}, "unknown"),
        ("waiting", {"pause": _PAUSE}, _RESUMES),
        ("waiting", {"pause": _PAUSE, "current_attempt": None}, "attempt 2 when the loop resumes"),
        ("waiting", {"loop_stopped": True}, _RESUMES),
        ("waiting", {"finished": _RETRY}, "attempt 3 at 14:00"),
        ("waiting", {"finished": _RETRY, "loop_stopped": True}, _RESUMES),
        ("waiting", {"finished": _SILENT}, "unknown"),
        ("waiting", {"finished": _AFTER_NINE}, "attempt 3 when #9 merges"),
        ("waiting", {"finished": _AFTER_NINE, "loop_stopped": True}, "attempt 3 when #9 merges"),
        ("waiting", {"finished": _AFTER_NINE, "pause": _PAUSE}, _RESUMES),
        ("done", {}, _ENDED),
        ("ready", {}, "unknown"),
        ("a state nobody named", {}, "unknown"),
        # A state at work speaks before a need does; a need speaks before any other state.
        ("running", {"need_kind": "question"}, "engine turn, then local checks"),
        ("quiet", {"need_kind": "question"}, "wait for a sign of life"),
        ("checking", {"need_kind": "approval"}, "checks, then merge"),
        ("partial", {"need_kind": "question"}, _ANSWER),
        ("partial", {"need_kind": "stopped"}, _APPROVE),
        ("failed", {"need_kind": "stopped"}, _SET_ASIDE),
        ("waiting", {"need_kind": "approval", "pause": _PAUSE}, _APPROVE),
        ("done", {"need_kind": "question"}, _ANSWER),
    ],
)
def test_each_state_and_need_has_its_sentence(state: str, changed: dict[str, Any], sentence: str) -> None:
    facts = _facts(state, **changed)
    own = [facts.finished] if facts.finished is not None else []
    assert _next_row(own, own, facts, _ISSUE) == sentence


def test_a_waiting_delivery_names_the_issue_the_idle_loop_says_holds_it() -> None:
    idle = _record("loop.idle", None, waiting=[_ISSUE], held_by=[9])
    assert _next_row([idle], [], _facts("waiting"), _ISSUE) == "attempt 3 when #9 merges"
    assert _next_row([idle], [], _facts("waiting"), _ISSUE + 1) == "unknown"


def test_the_choice_and_each_rule_split_from_it_stay_at_or_below_ten_with_no_limit_off() -> None:
    source = Path(needs.__file__)
    facts = PythonAdapter().read(source.parents[2], source)
    measured = {f.name: f.complexity or 0 for f in facts.functions or ()}
    rules = {rule.__name__ for rule in _NEXT_BY_STATE.values() if not isinstance(rule, str)}
    helpers = {
        "_next_row",
        "_next_needed",
        "_following_attempt",
        "_said_next",
        "_waiting_on_issue",
        "_held_by",
    }
    assert rules | helpers <= set(measured)
    assert {name: measured[name] for name in rules | helpers if measured[name] > _LIMIT} == {}
    text = source.read_text(encoding="utf-8")
    assert [code for code in ("C901", "PLR0911", "PLR0912") if code in text] == []
