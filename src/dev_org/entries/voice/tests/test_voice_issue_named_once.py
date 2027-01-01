"""A spoken answer names an issue in full once, then by number alone (VOICE-R8, issue #6079).

A listener in a car needs the short name once to know which issue is
meant, and the number alone after that so the answer stays short. These
play every voice tool over the reference story and each of its variants,
made-up records the plug-in reads when simulated, and check each issue a
``say`` names: the first time as "issue", its number and its short name,
and every later time by its number without the short name.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from dev_org.entries.voice.look.records import load_snapshot
from dev_org.entries.voice.say.common import MAX_SHORT_NAME, cut_at_word, named_once, outside_quotes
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

_ISSUE = re.compile(r"\bissue (\d+)\b", re.IGNORECASE)


def _spoken_names(variant: str | None) -> dict[int, str]:
    """Each issue of the reference story and the short name voice says for it."""
    issues = load_snapshot(SHOP, variant)["issues"]
    return {
        item["issue"]: item.get("short_name") or cut_at_word(item["title"], MAX_SHORT_NAME) for item in issues
    }


def misnamed(say: str, names: dict[int, str]) -> list[str]:
    """Each naming of an issue in a ``say`` that breaks VOICE-R8, in words."""
    outside = outside_quotes(say)
    seen: set[int] = set()
    problems: list[str] = []
    for match in _ISSUE.finditer(outside):
        number = int(match.group(1))
        name = names.get(number)
        if name is None:
            continue
        with_name = outside[match.end() :].startswith(f", {name}")
        if number not in seen and not with_name:
            problems.append(f"issue {number} is first named without its short name")
        if number in seen and with_name:
            problems.append(f"issue {number} is named again with its short name")
        seen.add(number)
    return problems


def _problems(tmp_path: pathlib.Path, variant: str | None) -> list[str]:
    """Every rule break in every tool's say for one variant, each with its say."""
    says = _look_says(tmp_path, variant) + _steer_says(tmp_path, variant)
    assert {tool for tool, _ in says} == {tool for tool, _ in LOOK_CALLS + STEER_CALLS}
    names = _spoken_names(variant)
    return [f"{tool}: {problem}: {say}" for tool, say in says for problem in misnamed(say, names)]


def test_the_check_tells_a_first_naming_from_a_later_one() -> None:
    """The check refuses a bare first naming and a repeated short name, and passes the rule."""
    names = {13: "two-decimal prices"}
    assert misnamed("Issue 13, two-decimal prices, runs. Issue 13 is fine.", names) == []
    assert misnamed("Issue 13 runs.", names) == ["issue 13 is first named without its short name"]
    assert misnamed("Issue 13, two-decimal prices. Send to issue 13, two-decimal prices?", names) == [
        "issue 13 is named again with its short name"
    ]
    assert misnamed('It said "issue 13 is done". Issue 13, two-decimal prices, runs.', names) == []


def test_the_shared_helper_keeps_the_short_name_at_the_first_naming_only() -> None:
    """The wording helper cuts each later full naming to the number, and its comma before a verb."""
    issues = [{"issue": 13, "short_name": "two-decimal prices"}, {"issue": 16, "short_name": "orders export"}]
    say = (
        "Issue 13, two-decimal prices, runs. If I stop, issue 13, two-decimal prices, goes on. "
        "Needs you: issue 16, orders export. Still waiting: issue 16, orders export, and issue 15."
    )
    assert named_once(say, issues) == (
        "Issue 13, two-decimal prices, runs. If I stop, issue 13 goes on. "
        "Needs you: issue 16, orders export. Still waiting: issue 16, and issue 15."
    )


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_say_names_an_issue_first_with_its_short_name(
    tmp_path: pathlib.Path, variant: str | None
) -> None:
    """The first time any say names an issue, it says "issue", the number and the short name."""
    found = [problem for problem in _problems(tmp_path, variant) if "first named" in problem]
    assert found == [], "\n".join(found)


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_say_names_an_issue_again_by_number_alone(tmp_path: pathlib.Path, variant: str | None) -> None:
    """Later in the same say, an issue is named by its number, without its short name again."""
    found = [problem for problem in _problems(tmp_path, variant) if "named again" in problem]
    assert found == [], "\n".join(found)
