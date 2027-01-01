"""The Needs you block is built in small steps, none over ten (issue #2570)."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.views.views import needs
from dev_org.core.observe.views.views.needs import _NEXT_BY_STATE, _Needs, _needs_you, _next_row
from dev_org.core.observe.views.views.needs_facts import _Facts

if TYPE_CHECKING:
    from dev_org.core.observe.log.log import LogRecord

_LIMIT = 10


@dataclass(frozen=True)
class _Record:
    """The two parts of a log record the needs block reads."""

    text: str = ""
    payload: dict[str, object] = field(default_factory=dict)


_FULL_ASK = _Record(
    text="ignored",
    payload={"asks": '"Which way?"', "answer_with": "do it", "read_first": "read it"},
)
_TEXT_ASK = _Record(text="question: Which way?")
_FINISHED = _Record(payload={"criteria": {"met": 2, "of": 3}})


def _facts(kind: str, ask: _Record | None, finished: _Record | None = None) -> _Facts:
    return _Facts(
        state="waiting",
        need_kind=kind,
        started=None,
        finished=cast("LogRecord | None", finished),
        open_ask=cast("LogRecord | None", ask),
        current_attempt=2,
        failures=2,
        of_limit=3,
        pr_number=None,
        protected=False,
        engine_done=False,
        pause=None,
        loop_stopped=False,
    )


_BAR = "-- #7 needs you: "
_ANSWER = 'dev-org answer 7 "<your answer>"'

_CASES = [
    (
        _facts("question", _FULL_ASK),
        _Needs(_BAR + "a question", "Which way?", (("answer with", "do it"), ("read first", "read it"))),
    ),
    (
        _facts("question", _TEXT_ASK),
        _Needs(
            _BAR + "a question",
            "Which way?",
            (("answer with", _ANSWER), ("read what led to it", "dev-org transcript 7")),
        ),
    ),
    (
        _facts("question", None),
        _Needs(
            _BAR + "a question",
            "",
            (("answer with", _ANSWER), ("read what led to it", "dev-org transcript 7")),
        ),
    ),
    (
        _facts("approval", _FULL_ASK),
        _Needs(_BAR + "an approval", "Which way?", (("read first", "read it"), ("then approve", "do it"))),
    ),
    (
        _facts("approval", None),
        _Needs(_BAR + "an approval", "", (("then approve", "dev-org approve 7"),)),
    ),
    (
        _facts("split", _FULL_ASK),
        _Needs(
            _BAR + "a split",
            "Which way?",
            (("read the proposed split", "read it"), ("then say yes", "do it")),
        ),
    ),
    (
        _facts("split", None, _FINISHED),
        _Needs(
            _BAR + "a split",
            "Out of time with 2 of 3 criteria met (claimed).",
            (("read the proposed split", "dev-org show 7"), ("then say yes", "dev-org approve 7")),
        ),
    ),
    (
        _facts("split", None),
        _Needs(
            _BAR + "a split",
            "Out of time with work unfinished (claimed).",
            (("read the proposed split", "dev-org show 7"), ("then say yes", "dev-org approve 7")),
        ),
    ),
    (
        _facts("stopped", _FULL_ASK),
        _Needs(_BAR + "it stopped", "Which way?", (("read first", "read it"), ("deliver it again", "do it"))),
    ),
    (
        _facts("stopped", None),
        _Needs(_BAR + "it stopped", "2 of 3 attempts failed.", (("deliver it again", "dev-org deliver 7"),)),
    ),
    (
        _facts("budget", None),
        _Needs(_BAR + "a budget", "2 of 3 attempts failed.", (("deliver it again", "dev-org deliver 7"),)),
    ),
]


@pytest.mark.parametrize(("facts", "expected"), _CASES)
def test_each_kind_of_need_gives_the_same_line_as_before(facts: _Facts, expected: _Needs) -> None:
    assert _needs_you(facts, 7) == expected


def test_the_next_step_is_looked_up_by_state_with_no_limit_switched_off() -> None:
    """The table is what the window reads: another entry gives another line (issue #2598)."""
    facts = replace(_facts("", None), state="quiet")
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(_NEXT_BY_STATE, "quiet", "from the table")
        assert _next_row([], [], facts, 7) == "from the table"
    assert "noqa" not in inspect.getsource(_next_row)


def test_no_function_in_the_needs_module_is_over_ten() -> None:
    path = Path(needs.__file__)
    facts = PythonAdapter().read(path.parents[3], path)
    steps = {f.name: f.complexity or 0 for f in facts.functions or ()}
    assert {"_needs_you", "_needs_for", "_next_row", "_waiting_on_issue"} <= set(steps)
    assert {name: cc for name, cc in steps.items() if cc > _LIMIT} == {}
