"""The Needs you block is built in small steps, none over ten (issue #2570)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.views import needs
from dev_org.core.views.needs import _Needs, _needs_you
from dev_org.core.views.needs_facts import _Facts

if TYPE_CHECKING:
    from dev_org.core.log import LogRecord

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


def _is_step(name: str) -> bool:
    return name.startswith(("_needs_you", "_split_", "_question_", "_approval_", "_stopped_", "_ask_"))


def test_no_function_that_builds_needs_you_is_over_ten() -> None:
    path = Path(needs.__file__)
    facts = PythonAdapter().read(path.parents[3], path)
    steps = {f.name: f.complexity or 0 for f in facts.functions or () if _is_step(f.name)}
    assert "_needs_you" in steps
    assert {name: cc for name, cc in steps.items() if cc > _LIMIT} == {}
