"""Every spoken answer stays one short line, and says no number its fields lack (VOICE-R3).

A crowded board is the hard case: forty ready issues, six running, six
things that wait on the operator and a loop paused for want of credit.
Each look tool answers on it, plain and simulated, and its ``say`` must
stay one line of at most 389 characters after any ``Simulated: ``
prefix and 400 with it. For status and what needs the operator, each
issue number and each count spoken must also be found in the fields.
"""

from __future__ import annotations

import copy
import json
import pathlib
import re
import shutil
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.plugin import VoicePlugin
from dev_org.entries.voice.say import MAX_SAY, MAX_TOTAL, SIMULATED_PREFIX, outside_quotes

if TYPE_CHECKING:
    from collections.abc import Callable

SHOP = pathlib.Path(__file__).resolve().parents[5] / "example" / "shop"
#: A title too long to say whole, given to every added issue instead of a short name.
LONG_TITLE = "The order confirmation e-mail shows the delivery date and the tracking link"
#: The fixture's issue each added issue is copied from: ready, running, split, question.
READY, RUNNING, QUESTION, SPLIT = 17, 13, 15, 16

#: Each look tool, and how the test asks it; some tools are asked twice.
LOOK_CALLS: dict[str, Callable[[VoicePlugin], dict[str, Any]]] = {
    "devorg_status": VoicePlugin.status,
    "devorg_whats_new": VoicePlugin.whats_new,
    "devorg_needs_me": VoicePlugin.needs_me,
    "devorg_needs_me one question": lambda plugin: plugin.needs_me(QUESTION),
    "devorg_needs_me one split": lambda plugin: plugin.needs_me(200),
    "devorg_delivery": lambda plugin: plugin.delivery(12),
    "devorg_delivery crowded": lambda plugin: plugin.delivery(140),
    "devorg_next": VoicePlugin.next_issue,
    "devorg_recap": VoicePlugin.recap,
    "devorg_recap night": lambda plugin: plugin.recap("night"),
}


def _copy_of(issue: dict[str, Any], number: int) -> dict[str, Any]:
    """An issue copied under a new number, named by its long title alone."""
    added = dict(copy.deepcopy(issue), issue=number, short_name=None, title=LONG_TITLE)
    needs = added.get("needs")
    if isinstance(needs, dict) and needs.get("kind") == "split":
        needs.update(read_first=f"dev-org show {number}", answer_with=f"dev-org approve {number}")
    elif isinstance(needs, dict):
        needs["answer_with"] = f'dev-org answer {number} "<your answer>"'
    return added


def _added_issues(base: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Forty ready issues, six running, and six that need the operator."""
    ready = [_copy_of(base[READY], number) for number in range(100, 140)]
    running = [_copy_of(base[RUNNING], number) for number in range(140, 146)]
    needs = [_copy_of(base[SPLIT if number % 2 == 0 else QUESTION], number) for number in range(200, 206)]
    return ready + running + needs


@pytest.fixture(scope="module")
def crowded(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    """The shop's records with a crowded board; the loop is paused by its ``no-credit`` variant."""
    folder = tmp_path_factory.mktemp("crowded") / "shop"
    shutil.copytree(SHOP, folder)
    board_file = folder / "board.json"
    board = json.loads(board_file.read_text())
    board["issues"] += _added_issues({issue["issue"]: issue for issue in board["issues"]})
    board_file.write_text(json.dumps(board))
    return folder


def _answer(folder: pathlib.Path, call: str, state: pathlib.Path, *, simulated: bool) -> dict[str, Any]:
    """One answer of a look tool on the crowded board, with a state folder of its own."""
    service = LookService(fixture_dir=folder, variant="no-credit", state_dir=state, simulated=simulated)
    return LOOK_CALLS[call](VoicePlugin(service))


@pytest.mark.parametrize("simulated", [False, True], ids=["plain", "simulated"])
@pytest.mark.parametrize("call", sorted(LOOK_CALLS))
def test_every_look_say_on_a_crowded_board_is_one_line_within_its_limit(
    crowded: pathlib.Path, tmp_path: pathlib.Path, call: str, *, simulated: bool
) -> None:
    """One line, at most 389 characters after the prefix and 400 with it (VOICE-R3)."""
    answer = _answer(crowded, call, tmp_path, simulated=simulated)
    say = answer["say"]
    assert answer["outcome"] in ("ok", "nothing"), answer
    assert "\n" not in say
    assert "\r" not in say
    assert say.startswith(SIMULATED_PREFIX) is simulated, say
    assert len(say.removeprefix(SIMULATED_PREFIX)) <= MAX_SAY, say
    assert len(say) <= MAX_TOTAL, say


# --------------------------------------------------------------------------
# Each spoken number is a field (VOICE-R3)
# --------------------------------------------------------------------------

#: A number said as an issue: "issue 16", or inside a command to type.
_ISSUE = re.compile(r"\b(?:[Ii]ssue|dev-org \w+) (\d+)\b")
#: A number said as an age or a length of time, which is not a count.
_TIME = re.compile(r"\b(\d+) (?:seconds?|minutes?|hours?|days?)\b")
#: "and 8 more": a count of the rest of a list that names the first few.
_MORE = re.compile(r"\b(\d+) more\b")
_NUMBER = re.compile(r"\b\d+\b")
_SENTENCE_END = re.compile(r"(?<=[.?]) ")


def _ints_in(value: object) -> set[int]:
    """Every whole number the fields hold, at any depth."""
    if isinstance(value, bool):
        return set()
    if isinstance(value, int):
        return {value}
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return set().union(*(_ints_in(item) for item in value))
    return set()


def _tally(items: list[Any], key: str) -> set[int]:
    """How many items of a list share each value of one key, or one key of their needs."""
    found: dict[object, int] = {}
    for item in items:
        if isinstance(item, dict):
            word = item.get(key) or (item.get("needs") or {}).get(key)
            found[word] = found.get(word, 0) + 1
    return set(found.values())


def _counts_in(value: object) -> set[int]:
    """Every count the fields hold: each number, each list's length, each tally by state or kind."""
    counts = _ints_in(value)
    if isinstance(value, dict):
        for item in value.values():
            counts |= _counts_in(item)
    if isinstance(value, list):
        counts |= {len(value)} | _tally(value, "state") | _tally(value, "kind")
        for item in value:
            counts |= _counts_in(item)
    return counts


def _issues_in(value: object) -> set[int]:
    """Every issue number the fields name under an ``issue`` key."""
    if isinstance(value, list):
        return set().union(set(), *(_issues_in(item) for item in value))
    if not isinstance(value, dict):
        return set()
    own = {value["issue"]} if isinstance(value.get("issue"), int) else set()
    return own.union(*(_issues_in(item) for item in value.values()))


def _named_before_more(sentences: list[str], index: int) -> int:
    """How many issues a list named before its "and N more" in sentence ``index``.

    The list stands in the same sentence, or, when that sentence names none,
    in the sentences before it. A paused loop named after the rest belongs
    to the list too (VOICE-R15).
    """
    here = set(_ISSUE.findall(sentences[index]))
    if here:
        return len(here)
    before = {number for sentence in sentences[:index] for number in _ISSUE.findall(sentence)}
    return len(before) + _loop_named_after(sentences, index)


def _loop_named_after(sentences: list[str], index: int) -> int:
    """1 when a paused loop is named after sentence ``index``, as the last item of a needs list."""
    return int(any(sentence.startswith("The loop is") for sentence in sentences[index + 1 :]))


def _unfounded_counts(sentences: list[str], counts: set[int]) -> list[str]:
    """Each count spoken that no field holds, in the words it was said in."""
    missing: list[str] = []
    for index, sentence in enumerate(sentences):
        named = _named_before_more(sentences, index)
        missing.extend(f"{more} more" for more in _MORE.findall(sentence) if int(more) + named not in counts)
        bare = _MORE.sub(" ", _TIME.sub(" ", _ISSUE.sub(" ", sentence)))
        missing.extend(number for number in _NUMBER.findall(bare) if int(number) not in counts)
    return missing


def _unfounded_numbers(answer: dict[str, Any]) -> list[str]:
    """Each issue number and count the ``say`` speaks that its fields do not hold."""
    spoken = outside_quotes(answer["say"].removeprefix(SIMULATED_PREFIX))
    issues = _issues_in(answer["data"])
    missing = [f"issue {number}" for number in _ISSUE.findall(spoken) if int(number) not in issues]
    return missing + _unfounded_counts(_SENTENCE_END.split(spoken), _counts_in(answer["data"]))


#: The answers whose numbers are checked: the plain shop, and the crowded board.
FACT_CALLS = ("devorg_status", "devorg_needs_me", "devorg_needs_me one question", "devorg_needs_me one split")


@pytest.mark.parametrize("records", ["shop", "crowded"])
@pytest.mark.parametrize("call", FACT_CALLS)
def test_each_number_said_by_status_and_needs_me_is_in_their_fields(
    crowded: pathlib.Path, tmp_path: pathlib.Path, call: str, records: str
) -> None:
    """Every issue number and count in the ``say`` is also a field (VOICE-R3)."""
    folder = crowded if records == "crowded" else SHOP
    answer = _answer(folder, call, tmp_path, simulated=False)
    assert _NUMBER.search(outside_quotes(answer["say"])), answer["say"]
    assert _unfounded_numbers(answer) == [], answer["say"]


def test_the_voice_page_names_both_tests_as_the_proof_of_its_length_rule() -> None:
    """VOICE-R3 on the voice page ends on a ``Proof:`` line that names the two tests here."""
    page = (SHOP.parents[1] / "spec" / "surfaces" / "voice.md").read_text()
    rule = page.split("**VOICE-R3**", 1)[1].split("\n\n", 1)[0]
    proof = next(line for line in rule.splitlines() if line.startswith("Proof: "))
    here = f"{pathlib.Path(__file__).relative_to(SHOP.parents[1]).as_posix()}::"
    for test in (
        test_every_look_say_on_a_crowded_board_is_one_line_within_its_limit,
        test_each_number_said_by_status_and_needs_me_is_in_their_fields,
    ):
        assert f"`{here}{test.__name__}`" in proof


def test_a_number_the_fields_lack_is_found() -> None:
    """The check itself: an issue and a count the fields do not hold are both named."""
    answer = {
        "say": "3 things need you. Issue 16, orders export, waits, and 1 more. Issue 99 waits.",
        "data": {"count": 2, "items": [{"issue": 16}, {"issue": 15}]},
    }
    assert _unfounded_numbers(answer) == ["issue 99", "3"]
