"""The plug-in's surface is the page's, frozen until the operator approves a change.

VOICE-R28 fixes what the plug-in declares: exactly nine tools, their inputs,
a description whose first line is one sentence within 60 characters, and the
read-only mark on the six look tools. VOICE-R31 freezes those declarations
and the instruction text of VOICE-E16: they must equal the page, the operator
approves them at the bridge and no session can, a changed description takes
that one tool out of the assistant's reach until it is approved again, and
changed instruction text takes every tool. VOICE-R32 finishes a tool only
when the assistant says by ear that it sees the tool and would pick it from
its first line for the question that line asks; that answer is kept with
the change that passes the gate.

The approval state stands in for the bridge, the operator's own program:
the plug-in only declares and reads reachability, and nothing here is
exposed as a tool a session could call.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
from typing import Any

import anyio
import pytest

from dev_org.voice.instruction import (
    INSTRUCTION_LINES,
    INSTRUCTION_TEXT,
    TOOL_DECLARATIONS,
    ApprovalState,
    ByEarAnswer,
    ToolDeclaration,
)
from dev_org.voice.plugin import INSTRUCTIONS, VoicePlugin, build_server

ROOT = pathlib.Path(__file__).resolve().parents[4]
PAGE = ROOT / "spec/surfaces/voice.md"

#: The closing sentence the bridge gives for a question to confirm
#: (VOICE-R16). It is the bridge's words, supplied to the plug-in, so a
#: test supplies one and the frozen part is the first line before it.
CLOSING = "Do you want me to send that?"

#: The question each first line asks, as the assistant hears it (VOICE-R32).
QUESTIONS = {
    "devorg_status": "How is dev-org doing?",
    "devorg_whats_new": "Anything new from dev-org?",
    "devorg_needs_me": "What needs me?",
    "devorg_delivery": "How is that issue going?",
    "devorg_next": "What will dev-org pick next?",
    "devorg_recap": "How did the night go?",
    "devorg_answer": "Answer that question for me.",
    "devorg_say": "Tell that delivery something.",
    "devorg_loop": "Start or stop the loop.",
}


def _page_tool_rows() -> list[tuple[str, str, str, str]]:
    """The nine tool rows of the page's tool table, as (name, class, line, input)."""
    rows: list[tuple[str, str, str, str]] = []
    for line in PAGE.read_text().splitlines():
        match = re.match(r"\| `(devorg_[a-z_]+)` \| (look|steer) \| ([^|]+) \| ([^|]+) \|", line)
        if match:
            rows.append((match[1], match[2], match[3], match[4]))
    return rows


def _page_inputs(cell: str) -> tuple[tuple[str, bool, int], ...]:
    """One input cell of the tool table as (name, required, step) triples."""
    if cell.strip() == "none":
        return ()
    first, _, rest = cell.partition("; then ")
    optional = "optional" in first
    inputs = tuple((name, not optional, 1) for name in re.findall(r"`([a-z_]+)`", first))
    if rest:
        inputs += tuple((name, True, 2) for name in re.findall(r"`([a-z_]+)`", rest))
    return inputs


def _page_instruction_text() -> str:
    """The lines of VOICE-E16 joined with one space, as VOICE-R31 fixes them."""
    lines = PAGE.read_text().splitlines()
    caption = next(i for i, line in enumerate(lines) if "**Example VOICE-E16.**" in line)
    opening = next(i for i in range(caption, len(lines)) if lines[i].strip() == "```text")
    closing = next(i for i in range(opening + 1, len(lines)) if lines[i].strip() == "```")
    return " ".join(lines[opening + 1 : closing])


def _by_ear(declarations: tuple[ToolDeclaration, ...]) -> tuple[ByEarAnswer, ...]:
    """By-ear answers saying each tool is seen and would be picked (VOICE-R32)."""
    return tuple(
        ByEarAnswer(
            tool=declaration.name,
            first_line=declaration.first_line,
            question=QUESTIONS[declaration.name],
            sees_tool=True,
            would_pick=True,
        )
        for declaration in declarations
    )


def _approved(
    declarations: tuple[ToolDeclaration, ...] = TOOL_DECLARATIONS,
    instruction: str = INSTRUCTION_TEXT,
) -> ApprovalState:
    """An approval state where the operator has approved at the bridge."""
    approval = ApprovalState()
    approval.approve(instruction, declarations, by_ear=_by_ear(declarations))
    return approval


def _plugin(
    approval: ApprovalState | None = None,
    declarations: tuple[ToolDeclaration, ...] = TOOL_DECLARATIONS,
    instruction: str = INSTRUCTION_TEXT,
    closing_sentence: str = "",
) -> VoicePlugin:
    return VoicePlugin(
        approval=approval,
        declarations=declarations,
        instruction_text=instruction,
        closing_sentence=closing_sentence,
    )


async def _listed_tools(plugin: VoicePlugin) -> list[Any]:
    """The tools a server built from this plug-in declares to the bridge."""
    return await build_server(plugin).list_tools()


def listed_tools(plugin: VoicePlugin) -> list[Any]:
    """The declared tools, listed in-process as the bridge would see them."""
    return anyio.run(lambda: _listed_tools(plugin))


def test_the_plug_in_declares_exactly_the_nine_tools_of_the_page() -> None:
    """Names, inputs, read-only marks and first lines equal the page's table."""
    rows = _page_tool_rows()
    assert [row[0] for row in rows] == [tool.name for tool in TOOL_DECLARATIONS]
    for (_, klass, first_line, cell), tool in zip(rows, TOOL_DECLARATIONS, strict=True):
        assert tool.first_line == first_line.strip()
        assert tool.read_only is (klass == "look")
        declared = tuple((spec.name, spec.required, spec.step) for spec in tool.inputs)
        assert declared == _page_inputs(cell), tool.name


def test_the_server_lists_the_frozen_nine_with_the_pages_inputs() -> None:
    """What the bridge lists: names, first lines, marks and input names."""
    listed = listed_tools(_plugin())
    rows = _page_tool_rows()
    assert [tool.name for tool in listed] == [row[0] for row in rows]
    for tool, (_, klass, first_line, cell) in zip(listed, rows, strict=True):
        assert tool.description == first_line.strip()
        hint = tool.annotations.read_only_hint if tool.annotations else None
        assert bool(hint) is (klass == "look"), tool.name
        assert set(tool.input_schema.get("properties", {})) == {name for name, _, _ in _page_inputs(cell)}


def test_each_first_line_is_one_sentence_within_sixty_characters() -> None:
    """VOICE-R28: the words that tell the tools apart come first, one sentence."""
    for tool in TOOL_DECLARATIONS:
        assert len(tool.first_line) <= 60, tool.name
        terminators = [char for char in tool.first_line if char in ".?"]
        assert terminators == [tool.first_line[-1]], tool.name


def test_the_instruction_text_is_the_lines_of_voice_e16_joined_with_one_space() -> None:
    """VOICE-R31: nothing equals the instruction text until this test passes."""
    assert _page_instruction_text() == INSTRUCTION_TEXT
    assert " ".join(INSTRUCTION_LINES) == INSTRUCTION_TEXT
    assert INSTRUCTIONS == INSTRUCTION_TEXT


def test_a_changed_description_takes_only_that_tool_out_of_reach_until_reapproved() -> None:
    """VOICE-R31: one changed description, one tool the assistant cannot see."""
    changed = tuple(
        dataclasses.replace(tool, first_line="What is dev-org about to pick?")
        if tool.name == "devorg_next"
        else tool
        for tool in TOOL_DECLARATIONS
    )
    approval = _approved()
    names = [tool.name for tool in listed_tools(_plugin(approval, changed))]
    assert "devorg_next" not in names
    assert len(names) == 8

    answers = (
        ByEarAnswer(
            tool="devorg_next",
            first_line="What is dev-org about to pick?",
            question=QUESTIONS["devorg_next"],
            sees_tool=True,
            would_pick=True,
        ),
    )
    approval.approve(INSTRUCTION_TEXT, changed, by_ear=answers)
    names = [tool.name for tool in listed_tools(_plugin(approval, changed))]
    assert "devorg_next" in names
    # The by-ear answer is kept with the change that passed the gate.
    assert approval.by_ear_answers[-1] == answers[0]


def test_changed_instruction_text_takes_every_tool_out_of_reach() -> None:
    """VOICE-R31: changed instruction text takes every tool, not one."""
    approval = _approved()
    changed = INSTRUCTION_TEXT.replace("Never guess one.", "Guess one.")
    assert listed_tools(_plugin(approval, instruction=changed)) == []

    approval.approve(changed, TOOL_DECLARATIONS, by_ear=_by_ear(TOOL_DECLARATIONS))
    assert len(listed_tools(_plugin(approval, instruction=changed))) == 9


def test_an_unapproved_surface_reaches_nothing() -> None:
    """Nothing is in the assistant's reach before the operator approves it."""
    assert listed_tools(_plugin(ApprovalState())) == []


def test_an_answer_that_would_not_pick_the_tool_does_not_pass_the_gate() -> None:
    """VOICE-R32: a tool is finished only when the assistant would pick it."""
    answers = list(_by_ear(TOOL_DECLARATIONS))
    answers[0] = dataclasses.replace(answers[0], would_pick=False)
    approval = ApprovalState()
    with pytest.raises(ValueError, match="would not pick"):
        approval.approve(INSTRUCTION_TEXT, TOOL_DECLARATIONS, by_ear=tuple(answers))
    assert approval.visible(TOOL_DECLARATIONS, INSTRUCTION_TEXT) == ()
    assert approval.by_ear_answers == ()


def test_the_bridges_closing_sentence_is_the_bridges_to_change() -> None:
    """VOICE-R16: the closing sentence is given by the bridge, not frozen here."""
    listed = {tool.name: tool.description for tool in listed_tools(_plugin(closing_sentence=CLOSING))}
    assert listed["devorg_loop"] == f"Start or stop dev-org's loop. {CLOSING}"
    assert listed["devorg_status"] == "Status of dev-org right now."
    assert len(listed) == 9
