"""The ``devorg`` plug-in: an MCP server the voice bridge can start (VOICE-R28).

The bridge starts this module from the plug-in manifest
(``plugins/devorg/manifest.json``) and talks to it over standard input
and output. It declares exactly nine tools: the six look tools, each
read-only, and the three steer tools, which answer through
:mod:`dev_org.entries.voice.steer` behind a spoken yes (VOICE-R16 to R19).
Every answer is one ``dev-org.voice.v1`` object whose
``say`` is built from its fields by :mod:`dev_org.entries.voice.say`.

What the plug-in declares is frozen (:mod:`dev_org.entries.voice.instruction`,
VOICE-R31): the nine tools, their first lines, inputs and read-only
marks, and the instruction text are the page's words, and the
operator's approval decides which of them stay in the assistant's
reach. A changed first line takes that one tool out until it is
approved again; changed instruction text takes every tool.

Started with ``--simulate`` (optionally ``--simulate <variant>``), the
plug-in plays the reference story from its fixture folder: every
``say`` begins ``Simulated: ``, ``simulated`` is true, and nothing
outside the fixture and the given state directory is read or changed.
The set clock may be moved with ``--clock`` or the ``DEVORG_CLOCK``
environment variable, and the fixture folder with ``--fixture`` or
``DEVORG_VOICE_FIXTURE``. Without ``--simulate`` the same records are
read from the folder the caller gives (``--records-dir`` or
``DEVORG_VOICE_RECORDS_DIR``), and the answers carry no prefix.

A real start holds the voice client's token from ``dev-org login
voice`` and answers ``not_allowed`` without one; simulate mode plays
a signed-in client. A step two is carried out only for a call the
bridge marks as the voice's (``--voice-marked``, or the
``DEVORG_VOICE_MARKED`` environment variable); simulate mode marks
its calls, a real start does not until the bridge does (OD-VOICE-6).

The surface is frozen (VOICE-R31): the nine declarations and the
instruction text of :mod:`dev_org.entries.voice.instruction` are the page's,
and the plug-in declares only what the operator's approval still
reaches. A changed declaration takes that tool out of the assistant's
reach until it is approved again; changed instruction text takes every
tool. Nothing a session can call approves. A stopped plug-in answers
nothing: no code is open and no tool answers (VOICE-R34).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import WithJsonSchema

from dev_org.entries.voice.codes import CODE_ALPHABET, CODE_LENGTH, CodeStore, TokenHolder
from dev_org.entries.voice.instruction import (
    INSTRUCTION_TEXT,
    TOOL_DECLARATIONS,
    ApprovalState,
    ToolDeclaration,
    frozen_approval,
)
from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import build_say
from dev_org.entries.voice.steer import SteerService, TokenValid
from dev_org.foundation.state import forms
from dev_org.foundation.support.identity import OpenTokenFileError, voice_token, voice_token_valid

#: The instruction text the plug-in gives the bridge for the assistant
#: (VOICE-E16). The frozen text lives in :mod:`dev_org.voice.instruction`
#: and equals the page; this name keeps the plug-in's own public face.
INSTRUCTIONS = INSTRUCTION_TEXT

#: An issue input: published as a whole number only (VOICE-R36), so the
#: assistant never sends a short name. A word sent anyway still reaches
#: the tool, which refuses it with a step (VOICE-R33) rather than a bare
#: validation error.
IssueNumber = Annotated[int | str, WithJsonSchema({"type": "integer"})]

#: The form of the one code a steer step one hands out (VOICE-R18): the
#: same alphabet and length the code store uses.
_CODE_FORM = re.compile(rf"[{re.escape(CODE_ALPHABET)}]{{{CODE_LENGTH}}}")

#: The words for a plug-in that answers nothing, whether stopped or
#: holding no records (VOICE-R34): no tool answers, so the assistant
#: says the frozen words and keeps nothing.
_NO_ANSWER = "no devorg_ tool answers: the plug-in is stopped or holds no records"


class NoToolAnswersError(RuntimeError):
    """The plug-in answers nothing, so no fact of dev-org left it (VOICE-R34)."""


def _env_marked() -> bool | None:
    """The bridge marking from the environment, when it says either way."""
    raw = os.environ.get("DEVORG_VOICE_MARKED")
    if raw is None:
        return None
    return raw.strip().lower() in ("1", "true", "yes", "voice")


def _default_fixture() -> Path:
    """The reference fixture of this repository, wherever it was installed."""
    package_root = Path(__file__).resolve().parents[4]
    for candidate in (package_root / "example" / "shop", Path.cwd() / "example" / "shop"):
        if candidate.exists():
            return candidate
    return package_root / "example" / "shop"


def _state_dir(arguments: argparse.Namespace) -> Path | None:
    """The folder holding the whats-new mark, when the caller gives one.

    A simulated start given none keeps its mark in memory, so it never
    reads dev-org's own state folder (VOICE-R30, BOX-R7).
    """
    if arguments.state_dir:
        return Path(arguments.state_dir)
    env_state = os.environ.get("DEVORG_VOICE_STATE_DIR")
    if env_state:
        return Path(env_state)
    return None if arguments.simulate is not None else forms.state_dir()


def _refuse_unknown_variant(fixture_dir: Path, variant: str | None) -> None:
    """Stop a start whose variant the fixture does not hold, naming those it does (VOICE-R30)."""
    if not variant or (fixture_dir / "variants" / f"{variant}.json").is_file():
        return
    names = sorted(path.stem for path in (fixture_dir / "variants").glob("*.json"))
    message = f"dev-org voice: no such variant: {variant}; the variants are: {', '.join(names) or 'none'}"
    raise SystemExit(message)


def _moment(raw: str | None) -> datetime | None:
    """An ISO 8601 time with its zone, or None when none was given."""
    if not raw:
        return None
    moment = datetime.fromisoformat(raw)
    return moment if moment.tzinfo is not None else moment.astimezone(UTC)


def _records_dir(arguments: argparse.Namespace) -> Path:
    """The folder of records to read: a flag, then the environment, then the reference fixture."""
    raw = (
        arguments.fixture
        or arguments.records_dir
        or os.environ.get("DEVORG_VOICE_FIXTURE")
        or os.environ.get("DEVORG_VOICE_RECORDS_DIR")
    )
    return Path(raw) if raw else _default_fixture()


def _token_check(arguments: argparse.Namespace) -> TokenValid:
    """How the caller's token is checked: a named file, nothing when simulated, or the login's token."""
    token_file = arguments.voice_token_file or os.environ.get("DEVORG_VOICE_TOKEN_FILE")
    if token_file:
        return lambda: voice_token_valid(Path(token_file))
    return None if arguments.simulate is not None else voice_token_valid


def _token_holder(arguments: argparse.Namespace) -> TokenHolder | None:
    """Who holds a code: the same token the check reads, nothing when simulated (VOICE-R18)."""
    token_file = arguments.voice_token_file or os.environ.get("DEVORG_VOICE_TOKEN_FILE")
    if token_file:
        return lambda: voice_token(Path(token_file))
    return None if arguments.simulate is not None else voice_token


def _voice_marked(arguments: argparse.Namespace) -> bool:
    """Whether calls count as the voice's: the flag, then the environment, then simulate mode."""
    if arguments.voice_marked is not None:
        return bool(arguments.voice_marked)
    env_marked = _env_marked()
    return env_marked if env_marked is not None else arguments.simulate is not None


def _now_utc() -> datetime:
    """The moment an answer without a set clock is read, in UTC."""
    return datetime.now(UTC)


class VoicePlugin:
    """The nine tools: six look over one service, three steer over another."""

    def __init__(  # noqa: PLR0913 - the services, the two yes gates, and the frozen surface
        self,
        service: LookService | None = None,
        *,
        steer_service: SteerService | None = None,
        token_valid: TokenValid = None,
        voice_marked: bool = True,
        approval: ApprovalState | None = None,
        declarations: tuple[ToolDeclaration, ...] = TOOL_DECLARATIONS,
        instruction_text: str = INSTRUCTION_TEXT,
        closing_sentence: str = "",
    ) -> None:
        """Bind the plug-in to the services that read and steer the records.

        ``token_valid`` (a callable or a boolean, None for valid) gates
        every tool: with no valid token a tool answers ``not_allowed``
        and reads nothing (VOICE-R27). ``voice_marked`` is the bridge's
        marking of these calls (OD-VOICE-6).

        ``approval`` is the operator's approval state, held at the
        bridge (VOICE-R31): the plug-in reads which declarations it
        still reaches and offers no way to approve anything itself.
        Without one it starts from the frozen approval shipped with
        this delivery. ``closing_sentence`` is the bridge's sentence
        for a question to confirm (VOICE-R16), presented after a steer
        tool's frozen first line.
        """
        self.service = service
        self.declarations = tuple(declarations)
        self.instruction_text = instruction_text
        self.closing_sentence = closing_sentence
        self.approval = (
            approval if approval is not None else frozen_approval(self.declarations, instruction_text)
        )
        self._open_code: str | None = None
        self._stopped = False
        self.steer_service: SteerService | None
        if steer_service is not None:
            self.steer_service = steer_service
            self.token_valid = token_valid if token_valid is not None else steer_service.token_valid
            self.voice_marked = steer_service.voice_marked
        elif service is not None:
            self.token_valid = token_valid
            self.voice_marked = voice_marked
            self.steer_service = SteerService(service, token_valid=token_valid, voice_marked=voice_marked)
        else:
            self.token_valid = token_valid
            self.voice_marked = voice_marked
            self.steer_service = None

    @property
    def open_code(self) -> str | None:
        """The one code held open in this process, if any (VOICE-R18)."""
        return self._open_code

    @property
    def has_open_code(self) -> bool:
        """Whether a steer question is open for a spoken yes."""
        return self._open_code is not None

    def hold_code(self, code: str) -> None:
        """Hold the code a steer step one has just handed out, in memory only.

        At most one code is open, for 120 seconds in the steer tools'
        own keeping; this slot is the plug-in-process memory a restart
        clears, so stopping and starting keeps no code (VOICE-R34).
        """
        if self._stopped:
            raise NoToolAnswersError(_NO_ANSWER)
        if _CODE_FORM.fullmatch(code) is None:
            msg = f"an open code is {CODE_LENGTH} characters from a-z and 0-9"
            raise ValueError(msg)
        self._open_code = code

    def visible_tools(self) -> tuple[ToolDeclaration, ...]:
        """The declarations the assistant may reach right now (VOICE-R31).

        A changed declaration is absent until approved again, and
        changed instruction text takes every tool. A stopped plug-in
        answers nothing at all.
        """
        if self._stopped:
            raise NoToolAnswersError(_NO_ANSWER)
        return self.approval.visible(self.declarations, self.instruction_text)

    def described_tools(self) -> list[dict[str, object]]:
        """The reachable tools as the bridge presents them to the assistant."""
        return [
            {
                "name": tool.name,
                "description": tool.description(self.closing_sentence),
                "read_only": tool.read_only,
                "inputs": tuple(spec.name for spec in tool.inputs),
            }
            for tool in self.visible_tools()
        ]

    def start(self) -> None:
        """Start answering again, with no code open: nothing was kept."""
        self._stopped = False

    def stop(self) -> None:
        """Stop answering and forget the open code: nothing is kept to send later."""
        self._stopped = True
        self._open_code = None

    @property
    def stopped(self) -> bool:
        """Whether the plug-in is stopped, so no tool answers (VOICE-R34)."""
        return self._stopped

    def _token_ok(self) -> bool:
        """Whether the caller holds a valid voice token."""
        if callable(self.token_valid):
            return bool(self.token_valid())
        return True if self.token_valid is None else bool(self.token_valid)

    def _no_token(self, tool: str, *, simulated: bool) -> dict[str, Any]:
        """No valid token: nothing is read (VOICE-R27, VOICE-E21)."""
        answer: dict[str, Any] = {
            "schema": "dev-org.voice.v1",
            "tool": tool,
            "outcome": "not_allowed",
            "reason": "no_token",
            "simulated": simulated,
            "read_at": (
                self.service.clock.isoformat().replace("+00:00", "Z")
                if self.service is not None and self.service.clock
                else _now_utc().replace(microsecond=0).isoformat().replace("+00:00", "Z")
            ),
            "sources": {"log": None, "board": None, "engine": None},
            "unreachable_since": None,
            "data": None,
        }
        answer["say"] = build_say(answer)
        return answer

    def _look(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """One look answer, with its ``say`` built from its fields."""
        service = self.service
        if self._stopped or service is None:
            raise NoToolAnswersError(_NO_ANSWER)
        if not self._token_ok():
            return self._no_token(tool, simulated=service.simulated)
        answer = service.call(tool, args)
        answer["say"] = build_say(answer)
        return answer

    def _steer(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """One steer answer from the steer service, beside the yes gates."""
        steer_service = self.steer_service
        if self._stopped or steer_service is None:
            raise NoToolAnswersError(_NO_ANSWER)
        steer_service.voice_marked = self.voice_marked
        steer_service.token_valid = self.token_valid
        answer = steer_service.call(tool, args)
        answer["say"] = build_say(answer)
        return answer

    def status(self) -> dict[str, Any]:
        """Status of dev-org right now."""
        return self._look("devorg_status", {})

    def whats_new(self) -> dict[str, Any]:
        """What is new in dev-org since I asked."""
        return self._look("devorg_whats_new", {})

    def needs_me(self, issue: IssueNumber | None = None) -> dict[str, Any]:
        """What waits on me in dev-org."""
        return self._look("devorg_needs_me", {"issue": issue} if issue is not None else {})

    def delivery(self, issue: IssueNumber) -> dict[str, Any]:
        """Progress of one dev-org issue."""
        return self._look("devorg_delivery", {"issue": issue})

    def next_issue(self) -> dict[str, Any]:
        """Next issue dev-org will pick, and why."""
        return self._look("devorg_next", {})

    def recap(self, period: str | None = None) -> dict[str, Any]:
        """Recap of dev-org's day or night."""
        return self._look("devorg_recap", {"period": period} if period else {})

    def answer(
        self,
        issue: IssueNumber | None = None,
        text: str | None = None,
        code: str | None = None,
    ) -> dict[str, Any]:
        """Answer a question dev-org asks you."""
        args: dict[str, Any] = {}
        if code is not None:
            args["code"] = code
        if issue is not None:
            args["issue"] = issue
        if text is not None:
            args["text"] = text
        return self._steer("devorg_answer", args)

    def say(
        self,
        issue: IssueNumber | None = None,
        text: str | None = None,
        code: str | None = None,
    ) -> dict[str, Any]:
        """Tell a running dev-org delivery something."""
        args: dict[str, Any] = {}
        if code is not None:
            args["code"] = code
        if issue is not None:
            args["issue"] = issue
        if text is not None:
            args["text"] = text
        return self._steer("devorg_say", args)

    def loop(self, action: str | None = None, code: str | None = None) -> dict[str, Any]:
        """Start or stop dev-org's loop."""
        args: dict[str, Any] = {}
        if code is not None:
            args["code"] = code
        if action is not None:
            args["action"] = action
        return self._steer("devorg_loop", args)


def build_server(plugin: VoicePlugin) -> MCPServer:
    """An MCP server named ``devorg``: the tools the approval still reaches.

    The gate reads the operator's approval (VOICE-R31): a declaration
    it does not reach is not declared, so the assistant cannot pick it.
    The instruction text is the frozen one the plug-in holds, a steer
    tool's description ends with the bridge's closing sentence
    (VOICE-R16), and a stopped plug-in declares nothing: no tool
    answers (VOICE-R34).
    """
    visible = () if plugin.stopped else plugin.visible_tools()
    server = MCPServer(name="devorg", instructions=plugin.instruction_text)
    read_only = ToolAnnotations(read_only_hint=True)
    handlers: dict[str, Any] = {
        "devorg_status": plugin.status,
        "devorg_whats_new": plugin.whats_new,
        "devorg_needs_me": plugin.needs_me,
        "devorg_delivery": plugin.delivery,
        "devorg_next": plugin.next_issue,
        "devorg_recap": plugin.recap,
        "devorg_answer": plugin.answer,
        "devorg_say": plugin.say,
        "devorg_loop": plugin.loop,
    }
    for tool in visible:
        server.tool(
            name=tool.name,
            description=tool.description(plugin.closing_sentence),
            annotations=read_only if tool.read_only else None,
            structured_output=True,
        )(handlers[tool.name])
    return server


def _parser() -> argparse.ArgumentParser:
    """The plug-in's own flags: simulate a variant, or read records as given."""
    parser = argparse.ArgumentParser(prog="devorg voice plug-in")
    parser.add_argument(
        "--simulate",
        nargs="?",
        const="",
        default=None,
        metavar="variant",
        help="play the reference story, optionally one named variant",
    )
    parser.add_argument("--variant", default=None, help="one named variant of the fixture")
    parser.add_argument("--fixture", default=None, help="the fixture or records folder to read")
    parser.add_argument("--records-dir", default=None, help="the records folder to read")
    parser.add_argument("--state-dir", default=None, help="the folder holding the whats-new mark")
    parser.add_argument("--clock", default=None, help="the set clock, as an ISO 8601 time")
    parser.add_argument("--last-asked", default=None, help="seed the whats-new mark for this client")
    parser.add_argument("--voice-token-file", default=None, help="the voice client's token file")
    parser.add_argument(
        "--voice-marked",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="whether the bridge marks these calls as the voice's",
    )
    return parser


def _plugin_from(argv: list[str] | None) -> VoicePlugin:
    """The plug-in the command line and the environment ask for; a flag wins over the environment."""
    arguments = _parser().parse_args(argv)
    fixture_dir = _records_dir(arguments)
    variant = arguments.variant or arguments.simulate or None
    _refuse_unknown_variant(fixture_dir, variant)
    service = LookService(
        fixture_dir=fixture_dir,
        variant=variant,
        clock=_moment(arguments.clock or os.environ.get("DEVORG_CLOCK")),
        state_dir=_state_dir(arguments),
        last_asked=_moment(arguments.last_asked or os.environ.get("DEVORG_VOICE_LAST_ASKED")),
        simulated=arguments.simulate is not None,
    )
    steer_service = SteerService(
        service,
        codes=CodeStore(holder=_token_holder(arguments)),
        token_valid=_token_check(arguments),
        voice_marked=_voice_marked(arguments),
    )
    return VoicePlugin(service, steer_service=steer_service)


def _refuse_open_token_file(argv: list[str] | None) -> None:
    """Read the token once at start, so a file others can read stops the plug-in (VOICE-R26)."""
    holder = _token_holder(_parser().parse_args(argv))
    if holder is None:
        return
    try:
        holder()
    except OpenTokenFileError as error:
        message = f"dev-org voice: {error}"
        raise SystemExit(message) from error


def main(argv: list[str] | None = None) -> None:
    """Start the plug-in on standard input and output, as the bridge does."""
    _refuse_open_token_file(argv)
    server = build_server(_plugin_from(argv))
    asyncio.run(server.run_stdio_async())


if __name__ == "__main__":
    main()


__all__ = [
    "INSTRUCTIONS",
    "TOOL_DECLARATIONS",
    "NoToolAnswersError",
    "ToolDeclaration",
    "VoicePlugin",
    "build_server",
    "main",
]
