"""A spoken answer's first sentence fits in 119 characters (VOICE-R4).

The listener may stop after the first sentence, and the bridge's combined
status keeps only its first 119 characters. These play every voice tool
over the reference story and each of its variants, look and steer alike,
with the simulate prefix in front, and measure the first sentence of each
``say``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import (
    MAX_FIRST_SAY,
    SIMULATED_PREFIX,
    build_say,
    first_or_split,
    split_sentences,
)
from dev_org.entries.voice.say.steer import _step1_stop, _stop_first_sentence
from dev_org.entries.voice.tests.test_voice_plain_english import (
    LOOK_CALLS,
    SHOP,
    STEER_CALLS,
    VARIANTS,
    _look_says,
    _steer_says,
)

if TYPE_CHECKING:
    import pathlib


def first_sentence(say: str) -> str:
    """The first sentence of a ``say``, its prefix included."""
    sentences = split_sentences(say)
    return sentences[0] if sentences else ""


def too_long(tool: str, variant: str | None, say: str) -> str | None:
    """A line naming the tool, the variant and the length, when the first sentence is too long."""
    first = first_sentence(say)
    if len(first) <= MAX_FIRST_SAY:
        return None
    return f"{tool} in variant {variant or 'default'}: {len(first)} characters: {first}"


def test_a_long_first_sentence_is_named_with_tool_variant_and_length() -> None:
    """A first sentence over the limit is reported; one at the limit is not."""
    fits = SIMULATED_PREFIX + "a" * (MAX_FIRST_SAY - len(SIMULATED_PREFIX) - 1) + "."
    long = fits[:-1] + "b. Then more."
    assert too_long("devorg_status", None, fits) is None
    assert too_long("devorg_next", "no-credit", long) == (
        f"devorg_next in variant no-credit: 120 characters: {first_sentence(long)}"
    )


def test_a_stop_read_back_counts_its_deliveries_when_their_names_are_too_long() -> None:
    """Two long names give way to a count; the second sentence still names each issue."""
    running = [
        {"issue": 13, "short_name": "two-decimal prices"},
        {"issue": 17, "short_name": "delivery date email"},
    ]
    answer = {"simulated": True}
    first = _stop_first_sentence(answer, {"checking_count": 1}, running)
    assert first == ("The loop is running 2 deliveries, and 1 pull request waits for checks.", False)
    plain = _stop_first_sentence({}, {"checking_count": 0}, running[:1])
    assert plain == ("The loop is running 1 delivery: issue 13, two-decimal prices.", True)
    say = _step1_stop(answer, {"checking_count": 1, "running": running}, datetime.now(UTC))
    assert "issue 13, two-decimal prices and issue 17, delivery date email go on" in say


#: Two short names at their longest, 32 characters each (VOICE-R8).
LONG_NAMES = {12: "empty cart message on every page", 14: "cart kept when the network drops"}


def _renamed(value: Any) -> Any:
    """A copy of answer fields with the issues of ``LONG_NAMES`` given their long names."""
    if isinstance(value, list):
        return [_renamed(item) for item in value]
    if not isinstance(value, dict):
        return value
    renamed = {key: _renamed(item) for key, item in value.items()}
    if value.get("issue") in LONG_NAMES and "short_name" in value:
        renamed["short_name"] = LONG_NAMES[value["issue"]]
    return renamed


def test_a_sentence_that_fits_is_kept_whole_and_one_that_does_not_moves_its_rest() -> None:
    """The helper keeps the room for the prefix, and moves the rest whole to a later sentence."""
    fits = "a" * (MAX_FIRST_SAY - len(SIMULATED_PREFIX) - 1) + "."
    assert first_or_split(fits, "Short.", "Later.") == [fits]
    assert first_or_split(fits[:-1] + "b.", "Short.", "Later.") == ["Short.", "Later."]


def test_a_wait_on_another_issue_moves_to_a_later_sentence_when_both_names_are_long(
    tmp_path: pathlib.Path,
) -> None:
    """Two long short names give a short first sentence; the next names the issue waited for."""
    look = LookService(fixture_dir=SHOP, variant=None, state_dir=tmp_path, simulated=True)
    answer = _renamed(look.call("devorg_delivery", {"issue": 14}))
    answer.pop("say", None)
    sentences = split_sentences(build_say(answer))
    assert too_long("devorg_delivery", None, sentences[0]) is None
    assert sentences[:2] == [
        "Simulated: Issue 14, cart kept when the network drops, is waiting for another issue to merge.",
        "It waits for issue 12, empty cart message on every page.",
    ]


def test_a_lost_source_with_a_long_reason_says_the_reason_in_a_later_sentence(tmp_path: pathlib.Path) -> None:
    """A long reason for a lost source is said whole after a first sentence that fits."""
    look = LookService(fixture_dir=SHOP, variant="log-down", state_dir=tmp_path, simulated=True)
    answer = look.call("devorg_status", {})
    reason = "the connection has been refused by the machine that keeps the log for this project"
    answer["data"]["unreachable"][0]["why_spoken"] = reason
    answer.pop("say", None)
    sentences = split_sentences(build_say(answer))
    assert too_long("devorg_status", "log-down", sentences[0]) is None
    assert sentences[0].startswith("Simulated: I cannot read dev-org's log for ")
    assert sentences[1] == f"{reason[:1].upper()}{reason[1:]}."


@pytest.mark.parametrize("variant", VARIANTS)
def test_the_first_sentence_fits_in_119_characters(tmp_path: pathlib.Path, variant: str | None) -> None:
    """No voice tool's first sentence, in any variant, passes 119 characters with its prefix."""
    says = _look_says(tmp_path, variant) + _steer_says(tmp_path, variant)
    assert {tool for tool, _ in says} == {tool for tool, _ in LOOK_CALLS + STEER_CALLS}
    assert all(say.startswith(SIMULATED_PREFIX) for _, say in says)
    broken = [line for tool, say in says if (line := too_long(tool, variant, say))]
    assert broken == [], "\n".join(broken)
