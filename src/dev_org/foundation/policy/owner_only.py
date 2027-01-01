"""The commands only the owner may carry out (P15, ADR-DEV-030, DEL-R23).

A command named in ``OWNER_ONLY_COMMANDS`` is never done on an agent's
behalf, not even with ``--yes`` and not even when the owner switched the
agent's tool on: the call is refused and waits among what needs the owner.
Merging covers the protected pull requests, approving covers every gate only
the owner clears.

``COMMAND_CLASSES`` sorts every command of the command line into one class.
An engine session may look and talk, but never steer or decide: a ``dev-org``
it runs itself with its attempt mark is refused (DEL-R23). A command missing
from the table counts as one that decides, so a new command cannot skip the check.
"""

from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType

#: Commands an agent may ask for but never perform itself.
OWNER_ONLY_COMMANDS: frozenset[str] = frozenset({"approve", "merge"})


class CommandClass(StrEnum):
    """What a command does to the organisation, as the operator's access names it."""

    #: Reads, or changes only the caller's own working copy.
    LOOK = "look"
    #: Sends words between sessions; the receiver still decides.
    TALK = "talk"
    #: Starts, stops or changes the work the organisation does.
    STEER = "steer"
    #: Says yes for the operator, or changes who may act.
    DECIDE = "decide"


_LOOK = (
    "attach", "check", "commands", "compare", "completion", "coverage", "docs", "doctor",
    "flow", "follow", "graph", "health", "issue-check", "issue-size", "iteration",
    "lessons", "log", "lookup", "losses", "model", "modules", "move", "needs",
    "next", "node", "places", "project", "quality", "ready-check", "roles",
    "session", "set-aside", "show", "spec-check", "stats", "status", "tests",
    "top", "transcript", "who", "workload",
)  # fmt: skip
_TALK = ("cooperate", "inbox", "knowledge", "message", "send", "thread")
_STEER = (
    "api", "audit", "backlog", "backup", "deliver", "deploy", "diagnose",
    "epics-file", "import", "init", "interrupt", "issue", "keep", "pause", "reconstruct",
    "restart", "resume", "sandbox", "say", "scenario", "start", "steer", "stop", "tmux",
    "update", "upgrade", "work",
)  # fmt: skip
_DECIDE = ("answer", "approve", "login", "merge", "sessions")

#: The class of every command; the tests check it names each command the parser has.
COMMAND_CLASSES: MappingProxyType[str, CommandClass] = MappingProxyType(
    {name: kind for kind, names in (
        (CommandClass.LOOK, _LOOK),
        (CommandClass.TALK, _TALK),
        (CommandClass.STEER, _STEER),
        (CommandClass.DECIDE, _DECIDE),
    ) for name in names}
)  # fmt: skip

#: The classes an engine session may never run (DEL-R23).
ENGINE_REFUSED: frozenset[CommandClass] = frozenset({CommandClass.STEER, CommandClass.DECIDE})


def is_owner_only(command: str) -> bool:
    """Whether only the owner may carry out this command."""
    return command in OWNER_ONLY_COMMANDS


def command_class(command: str) -> CommandClass:
    """The class of a command; one the table does not name counts as deciding."""
    return COMMAND_CLASSES.get(command, CommandClass.DECIDE)


def engine_may_run(command: str) -> bool:
    """Whether an engine session, carrying its attempt mark, may run this command."""
    return command_class(command) not in ENGINE_REFUSED


__all__ = [
    "COMMAND_CLASSES",
    "ENGINE_REFUSED",
    "OWNER_ONLY_COMMANDS",
    "CommandClass",
    "command_class",
    "engine_may_run",
    "is_owner_only",
]
