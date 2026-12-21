"""Each rule of the delivery review step refuses on its own (issue #2383).

``review_delivery`` walks small named rules: the message check picks the
flagged commits, the answer must hold a JSON object, a rewritten part is
kept only when it changes the body, and a reworded message is kept only for
a flagged commit and only when the check passes it. One test per rule.
"""

from __future__ import annotations

import json

import pytest

from dev_org.core.delivery.pr_review import (
    REVIEW_MISSING_LABEL,
    ReviewAnswerError,
    ReviewInput,
    _accepted_rewordings,
    _flagged_commits,
    _mended_body,
    _parse,
    _passes,
    review_delivery,
)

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
