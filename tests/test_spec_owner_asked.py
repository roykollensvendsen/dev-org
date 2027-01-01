"""The specification says when dev-org may ask the owner (issue #4499).

Work that gave up gets one new attempt with the strongest engine and is then
set aside for a daily report. These tests read the pages, so a later edit
cannot bring back the old rule, which asked the owner after three failures.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dev_org.model.names.labels import LABELS, STOPPED_LABEL

SPEC = Path(__file__).parent.parent / "spec"
BOARD = "surfaces/board-and-issues.md"


def _between(page: str, start: str, end: str) -> str:
    """The text of a page from ``start`` up to the next ``end``, on one line."""
    text = (SPEC / page).read_text(encoding="utf-8")
    begin = text.index(start)
    return " ".join(text[begin : text.index(end, begin + len(start))].split())


def _row(text: str, name: str) -> str:
    """The one table row whose first cell is ``name``."""
    found = re.search(rf"\| `{re.escape(name)}` \|.*?(?= \| `| \*\*|$)", text)
    assert found is not None, f"no row for {name}"
    return found.group(0)


RULES = {
    "DEL-R14": ("delivery.md", "**DEL-R46**"),
    "BOARD-R9": (BOARD, "No label chooses the engine."),
    "BOARD-R12": (BOARD, "### When an issue is ready"),
    "BOARD-R23": (BOARD, "**BOARD-R24**"),
}


@pytest.mark.parametrize("rule", RULES)
def test_work_that_gave_up_is_stopped_retried_once_and_set_aside(rule):
    """Each rule names the label, the one attempt with the strongest engine, and the end."""
    page, end = RULES[rule]
    text = _between(page, f"**{rule}**", end)
    for words in ("`stopped`", "strongest engine", "set aside"):
        assert words in text, f"{rule} does not say: {words}"
    assert "must ask the operator" not in text


def test_needs_human_is_only_for_the_owners_own_decisions():
    """BOARD-R12 closes the list, and no give-up row of BOARD-R23 adds the label."""
    rule = _between(BOARD, "**BOARD-R12**", "### When an issue is ready")
    assert "`needs:human` only for a question about the goal, an approval, money, access or deletion" in rule
    notes = _between(BOARD, "**BOARD-R23**", "**BOARD-R24**")
    for kind in ("stopped", "set-aside"):
        assert "needs:human" not in _row(notes, kind)


def test_the_loop_creates_the_stopped_label_with_the_words_of_board_r9():
    """The label table the loop creates from holds `stopped`, worded as BOARD-R9's row."""
    table = _between(BOARD, "**BOARD-R9**", "No label chooses the engine.")
    created = {label.name: label.description for label in LABELS}
    assert STOPPED_LABEL in created
    assert f"| `{STOPPED_LABEL}` | {created[STOPPED_LABEL]} |" in table


@pytest.mark.parametrize(
    ("page", "start", "end"),
    [
        (BOARD, "> **Settled decision OD-BOARD-14.**", "\n\n"),
        ("open-decisions.md", "On 25 December 2026 the owner settled", "\n\nThree of these"),
    ],
)
def test_the_settled_decision_records_its_date_its_count_and_its_sign(page, start, end):
    """Both pages give the rule, the date, the 127 of 179, and the sign that it is wrong."""
    text = _between(page, start, end)
    for words in ("25 December 2026", "127 of 179", "strongest engine", "daily report"):
        assert words in text
    assert "the count of work set aside grows three days in a row" in text


def test_the_examples_and_the_words_agree_and_the_ready_decisions_stand():
    """No example of used-up attempts asks the operator, and OD-BOARD-3 and OD-BOARD-10 hold."""
    log = _between("delivery.md", "**Example DEL-E12.**", "**Example DEL-E13.**")
    assert "set aside the strongest engine failed too" in log
    assert "#13 NEEDS YOU" not in log
    note = _between(BOARD, "**Example BOARD-E14.**", "**BOARD-R42**")
    assert "**Stopped.** #13 failed 3 of 3 attempts." in note
    assert "**Needs you" not in note
    words = _between("vocabulary.md", "# ", "\n## Action classes")
    assert '<a id="set-aside"></a>set aside' in words
    assert "| stopped | attempts used up" not in words
    ready = _between(BOARD, "> **Settled decision OD-BOARD-3.**", "\n\n")
    assert "Default: the operator only; dev-org adds `ready` only to the slices" in ready
    split = _between(BOARD, "> **Settled decision OD-BOARD-10.**", "\n\n")
    assert "Only a split the operator asked for waits for the yes" in split
