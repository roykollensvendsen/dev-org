"""Every spoken answer is in whole words, with no short form (VOICE-R25).

A short form such as ``PR`` or ``CI`` is clear on a screen and hard to
follow by ear, often while the owner is driving. These play every voice
tool over the reference story and each of its variants, and refuse a
``say`` that uses a word from the one short list outside double quotes.
"""

from __future__ import annotations

import pathlib
import shutil
from typing import Any

import pytest

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import build_say
from dev_org.entries.voice.say.common import ABBREVIATIONS, abbreviations_in
from dev_org.entries.voice.steer import SteerService

#: The reference story the voice plug-in reads when simulated.
SHOP = pathlib.Path(__file__).resolve().parents[5] / "example" / "shop"
VARIANTS = [None, *sorted(path.stem for path in (SHOP / "variants").glob("*.json"))]

#: Every look call, with each argument the reference story names.
LOOK_CALLS: list[tuple[str, dict[str, Any]]] = [
    ("devorg_status", {}),
    ("devorg_whats_new", {}),
    ("devorg_needs_me", {}),
    *[("devorg_needs_me", {"issue": number}) for number in (13, 15, 16, 99)],
    ("devorg_next", {}),
    *[("devorg_recap", {"period": period}) for period in ("day", "night", "yesterday")],
    *[("devorg_delivery", {"issue": number}) for number in (11, 12, 13, 14, 15, 16, 17, 99)],
]
#: Every steer call's step one; step two follows with the code it hands out.
STEER_CALLS: list[tuple[str, dict[str, Any]]] = [
    *[("devorg_answer", {"issue": number, "text": "use main"}) for number in (13, 15, 16, 99)],
    *[("devorg_say", {"issue": number, "text": "use the cache"}) for number in (11, 13, 15, 99)],
    *[("devorg_loop", {"action": action}) for action in ("start", "stop")],
]


def _steer_says(tmp_path: pathlib.Path, variant: str | None) -> list[tuple[str, str]]:
    """Each steer call's spoken words, step one and then step two."""
    says: list[tuple[str, str]] = []
    for index, (tool, args) in enumerate(STEER_CALLS):
        shop = tmp_path / f"shop-{index}"
        shutil.copytree(SHOP, shop)
        look = LookService(
            fixture_dir=shop, variant=variant, state_dir=tmp_path / f"state-{index}", simulated=True
        )
        steer = SteerService(look, seen_timeout=0, poll_interval=0)
        first = steer.call(tool, args)
        says.append((tool, first["say"]))
        if first.get("code"):
            says.append((tool, steer.call(tool, {**args, "code": first["code"]})["say"]))
    return says


def _look_says(tmp_path: pathlib.Path, variant: str | None) -> list[tuple[str, str]]:
    """Each look call's spoken words, built the way the plug-in builds them."""
    look = LookService(fixture_dir=SHOP, variant=variant, state_dir=tmp_path / "look", simulated=True)
    return [(tool, build_say(look.call(tool, args))) for tool, args in LOOK_CALLS]


def test_the_short_list_names_the_forms_the_issue_asks_for() -> None:
    """The list holds at least the six short forms of VOICE-R25's issue."""
    assert {"PR", "CI", "WIP", "ETA", "e.g.", "i.e."} <= ABBREVIATIONS


def test_a_short_form_is_found_outside_quotes_only() -> None:
    """A word on the list counts outside double quotes, and only as a whole word."""
    assert abbreviations_in("Its PR is open. CI is green.") == ["PR", "CI"]
    assert abbreviations_in("Work on it, e.g. today.") == ["e.g."]
    assert abbreviations_in('It asked: "Is the PR ready?"') == []
    assert abbreviations_in("Its pull request is open. PRICE and SPRINT are words.") == []


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_say_over_the_reference_story_uses_whole_words(
    tmp_path: pathlib.Path, variant: str | None
) -> None:
    """Every voice tool's say, in every variant, names no short form; a failure names tool and word."""
    says = _look_says(tmp_path, variant) + _steer_says(tmp_path, variant)
    assert {tool for tool, _ in says} == {tool for tool, _ in LOOK_CALLS + STEER_CALLS}
    found = [f"{tool} says {word!r}: {say}" for tool, say in says for word in abbreviations_in(say)]
    assert found == [], "\n".join(found)
