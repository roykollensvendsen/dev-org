"""Each rule of the delivery review step refuses on its own (issue #2383).

``review_delivery`` walks small named rules: the message check picks the
flagged commits, the answer must hold a JSON object, a rewritten part is
kept only when it changes the body, and a reworded message is kept only for
a flagged commit and only when the check passes it. One test per rule.
"""

from __future__ import annotations

import asyncio
import json
import selectors
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Self

import pytest
from claude_agent_sdk import ResultMessage

from dev_org.adapters.agents import claude_code
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.core.delivery.steps.delivery import pr_review
from dev_org.core.delivery.steps.delivery.pr_review import (
    DIFF_LIMIT,
    REVIEW_MISSING_LABEL,
    ReviewAnswerError,
    ReviewInput,
    _accepted_rewordings,
    _flagged_commits,
    _mended_body,
    _parse,
    _passes,
    review_delivery,
    review_prompt,
)
from dev_org.foundation.state.models import Attempt, Checkpoint

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Coroutine

    from dev_org.core.delivery.steps.delivery.pr_review import ReviewEngine, ReviewOutcome

WHERE = {"task_id": "t-1", "attempt_id": "a-1", "external_id": "GH-7"}
BODY = "## Intent\nOld intent.\n\n## What changed\nOld change.\n"


def _type_check(message: str) -> list[str]:
    return [] if message.startswith(("feat:", "fix:")) else ["no type"]


class _Engine:
    def __init__(self, answer: str) -> None:
        self.answer = answer

    def review_text(self, prompt: str, cwd: str) -> str:
        del prompt, cwd
        return self.answer


def test_the_message_check_alone_picks_the_flagged_commits_with_its_reason() -> None:
    flagged = _flagged_commits({"a": "feat: board", "b": "stuff"}, _type_check)
    assert flagged == {"b": ["no type"]}


def test_an_answer_without_a_json_object_is_refused_with_its_reason() -> None:
    with pytest.raises(ReviewAnswerError) as refused:
        _parse("I could not decide.")
    assert str(refused.value) == "the review answer holds no JSON object"


def test_a_refused_answer_opens_the_draft_marked_missing_with_the_same_reason() -> None:
    events: list[dict[str, object]] = []
    given = ReviewInput(issue="Board", diff="", commits={"a": "feat: board"}, body=BODY)
    outcome = review_delivery(_Engine("no json"), given, flags=_type_check, emit=events.append, where=WHERE)
    assert outcome.labels == [REVIEW_MISSING_LABEL]
    payload = events[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["error"] == "the review answer holds no JSON object"


def test_a_part_with_no_sentences_or_no_heading_is_left_as_drafted() -> None:
    answer: dict[str, object] = {
        "intent": ["  "],
        "push_on": ["A part the body has no heading for."],
        "changed": ["New."],
    }
    body, parts = _mended_body(BODY, answer)
    assert parts == ["What changed"]
    assert "Old intent." in body
    assert "New." in body


def test_a_rewording_for_a_commit_the_check_did_not_flag_is_refused() -> None:
    kept = _accepted_rewordings({"a": "feat: other"}, {"b": ["no type"]}, _type_check)
    assert kept == {}


def test_a_rewording_the_check_still_flags_is_refused() -> None:
    assert not _passes("still bad", _type_check)


def test_a_rewording_that_is_blank_or_not_text_is_refused() -> None:
    assert not _passes("   ", lambda _msg: [])
    assert not _passes(42, lambda _msg: [])


def test_offered_rewordings_that_are_not_a_mapping_are_refused() -> None:
    kept = _accepted_rewordings(json.loads('["fix: x"]'), {"b": ["no type"]}, _type_check)
    assert kept == {}


@pytest.mark.parametrize(("answer", "missing"), [('{"intent": ["New."]}', False), ("no json", True)])
def test_the_trace_records_how_many_seconds_the_review_took(
    monkeypatch: pytest.MonkeyPatch, answer: str, *, missing: bool
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(pr_review, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    class _TimedEngine(_Engine):
        def review_text(self, prompt: str, cwd: str) -> str:
            clock[0] += 200.26
            return super().review_text(prompt, cwd)

    events: list[dict[str, object]] = []
    given = ReviewInput(issue="Board", diff="", commits={"a": "feat: board"}, body=BODY)
    review_delivery(_TimedEngine(answer), given, flags=_type_check, emit=events.append, where=WHERE)
    (event,) = events
    payload = event["payload"]
    assert isinstance(payload, dict)
    assert (payload["missing"], payload["seconds"]) == (missing, 200.3)


def _prompt_for(diff: str) -> str:
    return review_prompt(ReviewInput(issue="Board", diff=diff, commits={}, body=BODY), {})


def test_a_long_diff_is_cut_with_a_line_saying_how_much_was_left_out() -> None:
    line = "+" + "x" * 99  # 101 characters with its line break, so the limit falls inside a line
    diff = "\n".join([line] * 1000)
    prompt = _prompt_for(diff)
    kept = prompt.count(line)
    left_out = len(diff) - (kept * 101 - 1)
    assert kept == DIFF_LIMIT // 101
    assert f"\n[The diff is cut here: {left_out} of its {len(diff)} characters are left out.]\n" in prompt


def test_a_long_diff_of_one_line_is_cut_at_the_limit() -> None:
    prompt = _prompt_for("~" * (DIFF_LIMIT + 5))
    assert prompt.count("~") == DIFF_LIMIT
    assert f"5 of its {DIFF_LIMIT + 5} characters are left out" in prompt


def test_a_diff_within_the_limit_is_given_whole() -> None:
    prompt = _prompt_for("~" * DIFF_LIMIT)
    assert prompt.count("~") == DIFF_LIMIT
    assert "The diff is cut here" not in prompt


class _SkippingSelector(selectors.DefaultSelector):
    """Turns every wait of the event loop into a jump of its clock, so minutes pass at once."""

    skipped = 0.0

    def select(self, timeout: float | None = None) -> list[tuple[selectors.SelectorKey, int]]:
        if timeout is not None and timeout > 0:
            self.skipped += timeout
            timeout = 0
        return super().select(timeout)


def _skipping_loop() -> asyncio.AbstractEventLoop:
    selector = _SkippingSelector()
    loop = asyncio.SelectorEventLoop(selector)
    loop.time = lambda: time.monotonic() + selector.skipped  # type: ignore[method-assign]
    return loop


def _run_skipping(main: Coroutine[object, object, str]) -> str:
    with asyncio.Runner(loop_factory=_skipping_loop) as runner:
        return runner.run(main)


@pytest.fixture
def session_taking(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], ClaudeCodeAdapter]:
    """The real adapter over a stand-in session that answers after the given number of seconds.

    Its answer reports any line about a cut diff it was given as a finding.
    """

    def adapter(seconds: float) -> ClaudeCodeAdapter:
        class _SlowClient:
            def __init__(self, _options: object) -> None: ...

            async def __aenter__(self) -> Self:
                return self

            async def __aexit__(self, *_exc: object) -> None: ...

            async def query(self, prompt: str) -> None:
                notes = [line for line in prompt.split("\n") if line.startswith("[The diff is cut here")]
                self.answer = json.dumps({"intent": ["New intent."], "findings": notes})

            async def receive_response(self) -> AsyncIterator[ResultMessage]:
                await asyncio.sleep(seconds)
                yield ResultMessage(
                    subtype="success",
                    duration_ms=0,
                    duration_api_ms=0,
                    is_error=False,
                    num_turns=1,
                    session_id="s-1",
                    result=self.answer,
                )

        monkeypatch.setattr(claude_code, "ClaudeSDKClient", _SlowClient)
        monkeypatch.setattr(asyncio, "run", _run_skipping)
        return ClaudeCodeAdapter()

    return adapter


def _review(engine: ReviewEngine) -> ReviewOutcome:
    events: list[dict[str, object]] = []
    long_diff = "~" * (DIFF_LIMIT + 5)
    given = ReviewInput(issue="Board", diff=long_diff, commits={"a": "feat: board"}, body=BODY)
    return review_delivery(engine, given, flags=_type_check, emit=events.append, where=WHERE)


@pytest.mark.parametrize("seconds", [181, 419])
def test_a_review_past_180_seconds_is_kept_and_was_told_its_long_diff_is_cut(
    session_taking: Callable[[float], ClaudeCodeAdapter], seconds: float
) -> None:
    outcome = _review(session_taking(seconds))
    assert not outcome.missing
    assert "New intent." in outcome.body
    assert f"5 of its {DIFF_LIMIT + 5} characters are left out" in outcome.comment


def test_the_review_has_420_seconds_and_a_cut_diff_and_other_turns_keep_180(
    session_taking: Callable[[float], ClaudeCodeAdapter],
) -> None:
    assert (claude_code.REVIEW_TIMEOUT, claude_code.TURN_TIMEOUT) == (420, 180)
    assert "characters are left out" in _review(session_taking(419)).comment
    assert _review(session_taking(421)).labels == [REVIEW_MISSING_LABEL]
    attempt = Attempt(id="a-1", task_id="t-1", engine_session_id="s-1")
    checkpoint = Checkpoint(id="c-1", attempt_id="a-1", task_id="t-1")
    with pytest.raises(TimeoutError):
        session_taking(181).continue_or_hand_over(attempt, checkpoint)
