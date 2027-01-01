"""Every refusal the voice tools give ends with one step (VOICE-R33).

A refusal leaves the operator, often driving, with something to say back:
what would fit, what to ask instead, or the command to type at a terminal.
These provoke every refusal the steer and look tools can return, through
the plug-in's own tool calls over a copy of the reference fixture, and
check the last sentence of each ``say`` against those three kinds. A
refusal without a step is named by its tool and its reason.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.plugin import VoicePlugin
from dev_org.entries.voice.say import SIMULATED_PREFIX, check_say, split_sentences
from dev_org.entries.voice.say.steer import REFUSAL_SAYS

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"
NOW = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)
SAY_TEXT = "Keep the currency symbol in front of the amount."
ANSWER_TEXT = "Use the card provider's own invoice product."

#: The outcomes that refuse what was asked; a reason of the steer refusal table refuses too.
REFUSING = frozenset(("refused", "bad_input", "not_allowed"))

#: The three kinds of step VOICE-R33 names, each as the last sentences it allows.
STEPS: dict[str, re.Pattern[str]] = {
    "the command to type": re.compile(r"At a terminal(?: on the hub)?: dev-org .+"),
    "what to ask instead": re.compile(
        r"(?:Ask me|Say|Tell me) .+\.|Which issue do you mean: .+\?|If .+, let me .+\."
    ),
    "what would fit": re.compile(
        r"(?:Running now|A question waits on|\d+ deliveries are running now)[: ].+\."
        r"|No (?:delivery is running|question is waiting|issue is ready yet)\.|.+ is ready\."
    ),
}


class Shop:
    """A plug-in over a copied fixture, its clock stopped, and its records to change."""

    def __init__(self, tmp_path: pathlib.Path, *, variant: str | None = None, **plugin_kwargs: Any) -> None:
        """Copy the fixture and start one plug-in over it."""
        self.dir = tmp_path / "shop"
        shutil.copytree(FIXTURE, self.dir)
        self.service = LookService(
            fixture_dir=self.dir,
            variant=variant,
            clock=NOW,
            state_dir=tmp_path / "state",
            simulated=True,
        )
        self.plugin = VoicePlugin(self.service, **plugin_kwargs)
        self.plugin.steer_service.seen_timeout = 0.0  # type: ignore[union-attr]

    def set_state(self, number: int, state: str) -> None:
        """Move one issue on the board to another state."""
        path = self.dir / "board.json"
        board = json.loads(path.read_text())
        for issue in board["issues"]:
            if issue["issue"] == number:
                issue["state"] = state
        path.write_text(json.dumps(board, indent=2) + "\n")

    def remove(self, number: int) -> None:
        """Take one issue off the board."""
        path = self.dir / "board.json"
        board = json.loads(path.read_text())
        board["issues"] = [issue for issue in board["issues"] if issue["issue"] != number]
        path.write_text(json.dumps(board, indent=2) + "\n")

    def lose(self, source: str) -> None:
        """Make one source unreachable."""
        path = self.dir / "sources.json"
        sources = json.loads(path.read_text())
        sources[source] = {
            "state": "unreachable",
            "since": "2026-12-02T08:28:00Z",
            "why": "connection refused",
            "why_spoken": "the connection has been refused",
        }
        path.write_text(json.dumps(sources, indent=2) + "\n")


def _code_expired(shop: Shop) -> dict[str, Any]:
    """A yes that comes after the question ran out."""
    step_one = shop.plugin.say(issue=13, text=SAY_TEXT)
    shop.service.clock = NOW + timedelta(seconds=121)
    return shop.plugin.say(code=step_one["code"])


def _code_used(shop: Shop) -> dict[str, Any]:
    """The same yes given a second time."""
    step_one = shop.plugin.say(issue=13, text=SAY_TEXT)
    shop.plugin.say(code=step_one["code"])
    return shop.plugin.say(code=step_one["code"])


def _changed_say(shop: Shop) -> dict[str, Any]:
    """A yes to words for a delivery that opened its pull request meanwhile."""
    step_one = shop.plugin.say(issue=13, text=SAY_TEXT)
    shop.set_state(13, "checking")
    return shop.plugin.say(code=step_one["code"])


def _changed_answer(shop: Shop) -> dict[str, Any]:
    """A yes to an answer for an issue taken off the board meanwhile."""
    step_one = shop.plugin.answer(issue=15, text=ANSWER_TEXT)
    shop.remove(15)
    return shop.plugin.answer(code=step_one["code"])


def _not_voice(shop: Shop) -> dict[str, Any]:
    """A yes the bridge does not mark as the voice's."""
    step_one = shop.plugin.answer(issue=15, text=ANSWER_TEXT)
    return shop.plugin.answer(code=step_one["code"])


def _lost(source: str) -> Callable[[Shop], dict[str, Any]]:
    """A steer step one while one source cannot be read."""

    def call(shop: Shop) -> dict[str, Any]:
        shop.lose(source)
        return shop.plugin.say(issue=13, text=SAY_TEXT)

    return call


#: Each refusal case: its name, the shop it needs, and the calls that provoke it.
CASES: list[tuple[str, dict[str, Any], Callable[[Shop], dict[str, Any]]]] = [
    ("answer to an issue with no question", {}, lambda s: s.plugin.answer(issue=13, text="Yes.")),
    ("answer to a decision", {}, lambda s: s.plugin.answer(issue=16, text="Split it.")),
    ("answer to a missing issue", {}, lambda s: s.plugin.answer(issue=30, text="Yes.")),
    ("answer with no words", {}, lambda s: s.plugin.answer(issue=15, text="")),
    ("answer with no issue number", {}, lambda s: s.plugin.answer(issue="abc", text="Yes.")),
    ("answer on an empty board", {"variant": "empty"}, lambda s: s.plugin.answer(issue="abc", text="Yes.")),
    ("words for a waiting issue", {}, lambda s: s.plugin.say(issue=15, text="Use the card provider.")),
    ("words for a missing issue", {}, lambda s: s.plugin.say(issue=30, text=SAY_TEXT)),
    ("words with nothing running", {"variant": "empty"}, lambda s: s.plugin.say(issue=30, text=SAY_TEXT)),
    ("words left empty", {}, lambda s: s.plugin.say(issue=13, text="")),
    ("words too long", {}, lambda s: s.plugin.say(issue=13, text="x" * 161)),
    ("a loop action it does not know", {}, lambda s: s.plugin.loop(action="pause")),
    ("a yes with an unknown code", {}, lambda s: s.plugin.say(code="z" * 24)),
    ("a yes too late", {}, _code_expired),
    ("a yes given twice", {}, _code_used),
    ("a yes after the delivery changed", {}, _changed_say),
    ("a yes after the question closed", {}, _changed_answer),
    ("a yes the bridge did not mark", {"voice_marked": False}, _not_voice),
    ("a steer with the log lost", {}, _lost("log")),
    ("a steer with the board lost", {}, _lost("board")),
    ("a steer with the engine lost", {}, _lost("engine")),
    ("a steer with no token", {"token_valid": False}, lambda s: s.plugin.say(issue=13, text=SAY_TEXT)),
    ("a look with no token", {"token_valid": False}, lambda s: s.plugin.needs_me()),
    ("a delivery with no issue number", {}, lambda s: s.plugin.delivery(issue="abc")),
    ("a delivery of a missing issue", {}, lambda s: s.plugin.delivery(issue=30)),
    ("a missing issue on an empty board", {"variant": "empty"}, lambda s: s.plugin.delivery(issue=30)),
    ("needs of no issue number", {}, lambda s: s.plugin.needs_me(issue="abc")),
    ("needs of a missing issue", {}, lambda s: s.plugin.needs_me(issue=30)),
    ("a recap of a time it does not know", {}, lambda s: s.plugin.recap(period="tomorrow")),
]


def step_kind(say: str) -> str | None:
    """The kind of step the last sentence of a ``say`` is, or None."""
    sentences = split_sentences(say.removeprefix(SIMULATED_PREFIX))
    last = sentences[-1] if sentences else ""
    return next((kind for kind, pattern in STEPS.items() if pattern.fullmatch(last)), None)


def missing_step(answer: dict[str, Any]) -> str | None:
    """A line naming the tool and the refusal, when its ``say`` ends without a step."""
    if step_kind(str(answer["say"])) is not None:
        return None
    return f"{answer['tool']} refused as {answer['reason']} with no step: {answer['say']}"


def _provoke(tmp_path: pathlib.Path, index: int) -> dict[str, Any]:
    """The answer of one refusal case, in a shop of its own."""
    _name, kwargs, provoke = CASES[index]
    plugin_kwargs = {key: value for key, value in kwargs.items() if key != "variant"}
    shop = Shop(tmp_path / str(index), variant=kwargs.get("variant"), **plugin_kwargs)
    return provoke(shop)


def _refusals(tmp_path: pathlib.Path) -> list[tuple[str, dict[str, Any]]]:
    """Every refusal case with the answer it gave."""
    return [(CASES[index][0], _provoke(tmp_path, index)) for index in range(len(CASES))]


def test_each_case_is_a_refusal_within_the_say_limits(tmp_path: pathlib.Path) -> None:
    """Every case refuses, and its say keeps every spoken limit (VOICE-R3, VOICE-R4, VOICE-R6)."""
    for name, answer in _refusals(tmp_path):
        refused = answer["outcome"] in REFUSING or answer["reason"] in REFUSAL_SAYS
        assert refused, (name, answer["outcome"], answer["reason"])
        assert "code" not in answer, name
        assert check_say(answer["say"]) == [], (name, answer["say"])


def test_every_refusal_reason_of_the_steer_tools_is_provoked(tmp_path: pathlib.Path) -> None:
    """A new refusal row is walked too: each reason the steer table speaks has a case."""
    reasons = {answer["reason"] for _name, answer in _refusals(tmp_path)}
    assert set(REFUSAL_SAYS) - reasons == set()
    assert "no_token" in reasons


def test_every_voice_refusal_ends_with_one_step(tmp_path: pathlib.Path) -> None:
    """The last sentence of each refusal is the command, the thing to ask, or what would fit."""
    broken = [f"{name}: {line}" for name, answer in _refusals(tmp_path) if (line := missing_step(answer))]
    assert broken == [], "\n".join(broken)


def test_a_refusal_without_a_step_is_named_by_tool_and_reason() -> None:
    """The check itself: a bare refusal is named; one ending on each kind of step is not."""
    bare = {"tool": "devorg_loop", "reason": "bad_input", "say": "I cannot. Nothing was done."}
    assert missing_step(bare) == (
        "devorg_loop refused as bad_input with no step: I cannot. Nothing was done."
    )
    for ending in ("At a terminal: dev-org start.", "Ask me again.", "Running now: issue 13, prices."):
        assert missing_step({**bare, "say": f"{SIMULATED_PREFIX}Nothing was done. {ending}"}) is None
