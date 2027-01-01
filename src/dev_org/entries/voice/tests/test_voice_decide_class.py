"""No voice tool can reach the decide class (VOICE-R21, OD-VOICE-2, issue #6467).

The decide class is everything the operator keeps for his own hand: an
approval of a merge or a split, a merge, a close or a delete, a rule
change, and a change to access or secrets. The voice plug-in offers
look and steer tools only. These tests hold that line where a new tool
would cross it: in what the plug-in lists to the bridge, and in what a
steer call reaches on the services behind it.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import anyio
import pytest

from dev_org.entries.voice.instruction import TOOL_DECLARATIONS, InputSpec, ToolDeclaration
from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.plugin import VoicePlugin, build_server
from dev_org.entries.voice.steer import SteerService

ROOT = Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"

#: The closing sentence a bridge adds to a steer tool's description (VOICE-R16).
CLOSING = "Do you want me to send that?"

#: Words that offer a decide-class action: approve, merge, close, delete,
#: a rule change, access, or a secret (OD-VOICE-2).
DECIDE_WORDS = re.compile(
    r"approv|merg|clos(e|ing)|delet|remov|rule|polic|access|permission|secret|"
    r"token|credential|password|grant|revok",
    re.IGNORECASE,
)

#: Function names on a service that would carry out a decide-class action.
#: The token check that gates every call is not one: it only reads.
DECIDE_FUNCTIONS = re.compile(
    r"approv|merg|close|delet|remov|rule|polic|access|permission|secret|credential|grant|revok",
    re.IGNORECASE,
)

#: Each steer tool's step one, as the voice page plays it on the fixture.
STEER_CALLS = (
    ("answer", {"issue": 15, "text": "Use the card provider's own invoice product."}),
    ("say", {"issue": 13, "text": "Keep the currency symbol in front of the amount."}),
    ("loop", {"action": "stop"}),
)


def decide_offers(tools: list[dict[str, Any]]) -> list[str]:
    """Each tool name, description or input name that offers a decide action."""
    texts = [str(text) for tool in tools for text in (tool["name"], tool["description"], *tool["inputs"])]
    return [text for text in texts if DECIDE_WORDS.search(text)]


def _offered(listed: Any) -> dict[str, Any]:
    """One listed MCP tool as its name, description and input names."""
    inputs = tuple(listed.input_schema.get("properties", {}))
    return {"name": listed.name, "description": listed.description or "", "inputs": inputs}


def served_tools(plugin: VoicePlugin) -> list[dict[str, Any]]:
    """The tools the plug-in's server lists to the bridge, in-process."""
    listed = anyio.run(build_server(plugin).list_tools)
    return [_offered(tool) for tool in listed]


def declared_tools(plugin: VoicePlugin) -> list[dict[str, Any]]:
    """Every tool the plug-in declares, reached by the approval or not."""
    return [
        {
            "name": tool.name,
            "description": tool.description(CLOSING),
            "inputs": tuple(spec.name for spec in tool.inputs),
        }
        for tool in plugin.declarations
    ]


def test_the_word_check_catches_a_served_tool_that_offers_a_merge() -> None:
    """A steer tool widened to merge, and to take a secret, is caught as the bridge sees it."""
    widened = ToolDeclaration(
        "devorg_loop",
        "Start or stop dev-org's loop, or merge a pull request.",
        read_only=False,
        inputs=(InputSpec("action", required=True, step=1), InputSpec("secret", required=True, step=1)),
    )
    plugin = VoicePlugin(declarations=(*TOOL_DECLARATIONS[:-1], widened), closing_sentence=CLOSING)
    merge_line = f"Start or stop dev-org's loop, or merge a pull request. {CLOSING}"
    assert decide_offers(served_tools(plugin)) == [merge_line]
    assert decide_offers(declared_tools(plugin)) == [merge_line, "secret"]
    assert decide_offers([{"name": "devorg_merge", "description": "", "inputs": ()}]) == ["devorg_merge"]


def test_no_voice_tool_offers_a_decide_class_action() -> None:
    """Criterion 1: every declared and every served tool names only look or steer."""
    plugin = VoicePlugin(closing_sentence=CLOSING)
    declared = declared_tools(plugin)
    served = served_tools(plugin)
    assert [tool["name"] for tool in declared] == [tool.name for tool in TOOL_DECLARATIONS]
    assert {tool["name"] for tool in served} <= {tool["name"] for tool in declared}
    assert len(served) == len(TOOL_DECLARATIONS)
    assert decide_offers(declared) == []
    assert decide_offers(served) == []


class DecideTrap:
    """A service stand-in that records every decide-class function it is asked for.

    It forwards everything else to the real service it wraps, so the
    steer tools run their whole dialogue, and it offers a merge, an
    approve, a close and a delete that a call could reach.
    """

    def __init__(self, inner: object) -> None:
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "reached", [])

    def __getattr__(self, name: str) -> Any:
        if DECIDE_FUNCTIONS.search(name):
            self.reached.append(name)
        return getattr(self._inner, name)

    def __setattr__(self, name: str, value: object) -> None:
        setattr(self._inner, name, value)

    def merge(self, *_args: object, **_kwargs: object) -> None:
        self.reached.append("merge")

    def approve(self, *_args: object, **_kwargs: object) -> None:
        self.reached.append("approve")

    def close(self, *_args: object, **_kwargs: object) -> None:
        self.reached.append("close")

    def delete(self, *_args: object, **_kwargs: object) -> None:
        self.reached.append("delete")


def trapped_plugin(tmp_path: Path) -> tuple[VoicePlugin, DecideTrap, DecideTrap]:
    """The plug-in over a copied fixture, both of its services behind a trap."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    look = LookService(fixture_dir=shop, state_dir=tmp_path / "state", simulated=True)
    look_trap = DecideTrap(look)
    steer_trap = DecideTrap(SteerService(look_trap, seen_timeout=0.2, poll_interval=0.05))  # type: ignore[arg-type]
    plugin = VoicePlugin(look_trap, steer_service=steer_trap)  # type: ignore[arg-type]
    return plugin, look_trap, steer_trap


def test_the_trap_records_a_reached_decide_function(tmp_path: Path) -> None:
    """The trap itself: a call to merge or a lookup of approve is recorded."""
    _plugin, look_trap, _steer_trap = trapped_plugin(tmp_path)
    look_trap.merge()
    getattr(look_trap, "approve_split", None)
    assert look_trap.reached == ["merge", "approve_split"]


@pytest.mark.parametrize(("tool", "args"), STEER_CALLS)
def test_no_steer_call_reaches_a_decide_function(tmp_path: Path, tool: str, args: dict[str, Any]) -> None:
    """Criterion 2: step one and the spoken yes of each steer tool reach no decide function."""
    plugin, look_trap, steer_trap = trapped_plugin(tmp_path)
    call = getattr(plugin, tool)
    step_one = call(**args)
    assert step_one["outcome"] == "needs_yes"
    done = call(code=step_one["code"])
    assert done["outcome"] in ("ok", "sent")
    assert look_trap.reached == []
    assert steer_trap.reached == []


def test_a_decide_request_by_voice_is_refused_and_reaches_nothing(tmp_path: Path) -> None:
    """Criterion 2: asking by voice to approve a split is refused, with no decide call."""
    plugin, look_trap, steer_trap = trapped_plugin(tmp_path)
    refused = plugin.answer(issue=16, text="Split it.")
    assert refused["reason"] == "decide_class"
    assert "code" not in refused
    assert look_trap.reached == []
    assert steer_trap.reached == []
