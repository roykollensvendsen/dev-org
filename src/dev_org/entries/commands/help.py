"""The fixed shape of every help text (CLI-R29, CLI-R32).

Every ``dev-org <command> --help`` prints the same parts in the same order:
purpose, usage, at most three sentences, examples, options, exit codes and
see also. RFC one day: they are written here, not repeated in the parser, so
no two commands reach a newcomer in a different order. A line that starts
with ``$`` is a command the operator can type as it stands: it cites no issue
and no code name, so a newcomer can run it and see it work.

This page also owns the two lists ``dev-org --help`` shows. The everyday
groups (Start here, See, Do, Talk, Setup) order the commands an operator
reaches for; the reports and administration line names the rest. A command
the specification names but this generation does not have is marked
``(not built yet)`` and, run, prints an error and exits 5 (CLI-R32).

The parser (CLI-R30) still builds the real arguments: this module carries the
words ``--help`` adds around them, not the grammar itself.
"""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from dev_org.entries.cli.help_examples import SHOWN, Shown

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable

#: The parts that come after the parser's own options in ``--help``, one
#: group per everyday stage. ``None`` marks a command the specification names
#: and this generation does not have (CLI-R32 gets a symbol, not a guess).
#: The order is the order the operator reads, newest and most useful first.
_COMMAND_HELP: dict[str, dict[str, object]] = {
    "status": {
        "purpose": "what runs, what is next, what needs you",
        "examples": ("dev-org status",),
        "exit": ((0, "done (again nothing is not a fault)"), (1, "nothing to show is a fault")),
        "see_also": ("dev-org next", "dev-org flow"),
    },
    "next": {
        "purpose": "what would be picked next, and why",
        "examples": ("dev-org next",),
        "exit": ((0, "named a pick or said there is none"), (3, "the board cannot be read")),
        "see_also": ("dev-org status", "dev-org deliver"),
    },
    "graph": {
        "purpose": "the backlog's dependency graph: each open issue in order, its state and its waits",
        "examples": ("dev-org graph", "dev-org graph --json", "dev-org graph --detail 13"),
        "exit": ((0, "printed"), (1, "no such open issue"), (3, "the board cannot be read")),
        "see_also": ("dev-org status", "dev-org next"),
    },
    "health": {
        "purpose": "one screen answers the tilsyn's agenda",
        "examples": ("dev-org health",),
        "exit": ((0, "printed, read-only, whether or not everything is well"),),
        "see_also": ("dev-org status", "dev-org next"),
    },
    "log": {
        "purpose": "what happened, newest last; --follow keeps reading",
        "examples": ("dev-org log", "dev-org log 13"),
        "exit": ((0, "printed"), (2, "a time that cannot be read"), (3, "the log cannot be read")),
        "see_also": ("dev-org transcript", "dev-org status"),
    },
    "iteration": {
        "purpose": "print one iteration's report from the board and the log, writing nothing",
        "examples": ("dev-org iteration report 3",),
        "exit": (
            (0, "printed"),
            (1, "no such iteration"),
            (2, "no number given"),
            (3, "the board or the log cannot be read"),
        ),
        "see_also": ("dev-org log", "dev-org needs"),
    },
    "coverage": {
        "purpose": "list each requirement of a specification with the epics that name it, uncovered last",
        "examples": ("dev-org coverage --spec spec", "dev-org coverage --spec spec --epic epic.md"),
        "exit": (
            (0, "every requirement covered"),
            (1, "some belong to no epic, listed with their count"),
            (2, "no specification given or an epic file unreadable"),
            (3, "the board cannot be read"),
        ),
        "see_also": ("dev-org project", "dev-org spec-check"),
    },
    "project": {
        "purpose": "check that every requirement of a project's specification belongs to an open epic",
        "examples": ("dev-org project requirements --spec docs/specification.md",),
        "exit": (
            (0, "every requirement covered"),
            (1, "some belong to no epic, listed"),
            (2, "no readable specification"),
            (3, "the board cannot be read"),
        ),
        "see_also": ("dev-org issue-check", "dev-org graph"),
    },
    "issue-check": {
        "purpose": "check an issue body against the slice grammar, or sweep every open issue",
        "examples": (
            "dev-org issue-check 17",
            "dev-org issue-check --file body.md",
            "dev-org issue-check --all",
        ),
        "exit": (
            (0, "the body follows (or none breaks with --all)"),
            (1, "a body breaks it"),
            (3, "board unreadable"),
        ),
        "see_also": ("dev-org ready-check", "dev-org show"),
    },
    "issue-size": {
        "purpose": "which issue traits made deliveries end unfinished in the last 14 days",
        "examples": ("dev-org issue-size", "dev-org issue-size --json"),
        "exit": ((0, "printed"),),
        "see_also": ("dev-org issue-check",),
    },
    "show": {
        "purpose": "one issue: state, attempts, pull request, checks",
        "examples": ("dev-org show 13",),
        "exit": ((0, "printed"), (1, "no such issue"), (3, "the board cannot be read")),
        "see_also": ("dev-org log", "dev-org next"),
    },
    "transcript": {
        "purpose": "what the engine said and did",
        "examples": ("dev-org transcript 13",),
        "exit": ((0, "printed or there is none"), (3, "cannot be read")),
        "see_also": ("dev-org log",),
    },
    "start": {
        "purpose": "start the loop, or look once with --once",
        "examples": ("dev-org start", "dev-org start --once"),
        "exit": ((0, "the state that now holds"),),
        "see_also": ("dev-org stop", "dev-org status"),
    },
    "stop": {
        "purpose": "stop the loop, or end one issue's attempt now",
        "examples": ("dev-org stop", "dev-org stop 13 --dry-run", "dev-org stop 13"),
        "exit": ((0, "stopped or already stopped"), (1, "no attempt running")),
        "see_also": ("dev-org start", "dev-org status"),
    },
    "deliver": {
        "purpose": "deliver one issue now",
        "examples": ("dev-org deliver 17",),
        "exit": ((0, "started"), (1, "refused"), (3, "the board cannot be read")),
        "see_also": ("dev-org next", "dev-org log"),
    },
    "say": {
        "purpose": "send words into a running delivery",
        "examples": ('dev-org say 13 "Keep the currency symbol."',),
        "exit": ((0, "said"), (1, "nothing runs, or the engine refused"), (3, "the log cannot be reached")),
        "see_also": ("dev-org answer", "dev-org log"),
    },
    "answer": {
        "purpose": "answer a question that waits on you",
        "examples": ('dev-org answer 15 "Use the card provider."',),
        "exit": ((0, "answered"), (1, "no such issue"), (2, "typed wrongly")),
        "see_also": ("dev-org say",),
    },
    "approve": {
        "purpose": "say yes to what is proposed (a merge, a split)",
        "examples": ("dev-org approve 16",),
        "exit": ((0, "approved"), (1, "nothing to approve")),
        "see_also": ("dev-org show", "dev-org status"),
    },
    "attach": {
        "purpose": "go to dev-org's tmux session, or to one delivery",
        "examples": ("dev-org attach", "dev-org attach 13"),
        "exit": (
            (0, "attached or switched"),
            (1, "no terminal"),
            (3, "tmux missing or old"),
            (4, "devorg is not ours"),
        ),
        "see_also": ("dev-org status",),
    },
    "doctor": {
        "purpose": "is everything this program needs in place?",
        "examples": ("dev-org doctor",),
        "exit": ((0, "all in place"), (1, "something a delivery needs is missing")),
        "see_also": ("dev-org init",),
    },
    "whoami": {
        "purpose": "who am I here, and what may I do",
        "examples": ("dev-org whoami",),
        "exit": ((0, "printed"), (5, "not built yet")),
        "see_also": ("dev-org status",),
        "not_built": True,
    },
    "login": {
        "purpose": "give the voice client its token, or take it back",
        "examples": ("dev-org login voice", "dev-org login voice --days 30", "dev-org login --revoke"),
        "exit": ((0, "done"), (2, "typed wrongly"), (4, "not allowed")),
        "see_also": ("dev-org doctor",),
    },
    "init": {
        "purpose": "map the repo, CI, board, and resources; establish project links",
        "examples": ("dev-org init",),
        "exit": ((0, "nothing is missing, or --hub set one hub up"), (1, "something is missing")),
        "see_also": ("dev-org doctor", "dev-org check"),
    },
}  # fmt: skip

#: What each exit code means on every command (CLI-R6, P7). A command with no
#: codes of its own in the table above answers with these.
_SHARED_EXIT_CODES: tuple[tuple[int, str], ...] = (
    (0, "done"),
    (1, "refused or failed"),
    (2, "typed wrongly"),
    (3, "cannot reach"),
    (4, "not allowed"),
    (5, "not built yet"),
)

#: The exit codes of a command that has no written help block above, where
#: its codes differ from the shared ones (``steer`` refuses a task with no
#: session with exit 1, CLI-R28).
_OWN_EXIT_CODES: dict[str, tuple[tuple[int, str], ...]] = {
    "steer": (
        (0, "delivered"),
        (1, "no engine session is recorded for the task or attempt"),
        (2, "typed wrongly"),
        (3, "the engine or the log cannot be reached"),
        (4, "not allowed"),
    ),
}

#: The reports and administration commands of CLI-R34, named on one line.
REPORTS = "workload, compare, flow, knowledge, cooperate, reconstruct, node, model, roles, update, restart"

#: The old name of a command, and what it is now (CLI-R33). ``None`` means
#: the new name is not built this generation, so the old one keeps working
#: while still warning that it is the name in use.
_OLD_NAMES: dict[str, str | None] = {
    "work": "next then deliver",
    "follow": "log",
    "session": "transcript",
    "steer": None,  # say is built on slice 5
}


def old_name_warning(command: str, args: object | None = None) -> str | None:
    """The one warning an old name prints before it runs, or ``None``.

    ``follow`` also accepts the old ``--task`` spelling of the issue and the
    old ``--watch`` interval, and ``--cursor`` with the four identity options
    are accepted, ignored and named (CLI-R33).
    """
    now = _OLD_NAMES.get(command)
    if now is None:
        return None
    extras = ""
    if args is not None and command == "follow":
        named = [
            flag
            for flag in ("--cursor", "--actor", "--project", "--org", "--role")
            if getattr(args, flag.strip("-").replace("-", "_"), None)
        ]
        if named:
            extras = f"; ignored: {' '.join(named)}"
    return f'"{command}" is now "{now}"; the old name ends with this generation{extras}'


def old_option_warning(command: str, option: str, word: str) -> str:
    """The warning an old option that is now a word prints (CLI-R33, issue #280).

    ``dev-org sessions --sessions-action revoke`` is now
    ``dev-org sessions revoke``; the old spelling works for one generation.
    """
    return f'"{command} {option} {word}" is now "{command} {word}"; the old name ends with this generation'


def not_built(name: str) -> bool:
    """Whether ``name`` is named by the specification but not built yet (CLI-R32)."""
    entry = _COMMAND_HELP.get(name)
    return bool(entry and entry.get("not_built"))


def not_built_commands() -> tuple[str, ...]:
    """Every command this page marks as named by the specification and not built yet (CLI-R32)."""
    return tuple(name for name in _COMMAND_HELP if not_built(name))


def not_built_block() -> str:
    """The lines ``dev-org --help`` shows for the commands not built yet, each marked (CLI-R32)."""
    lines = [
        f"  {name:<12} {_COMMAND_HELP[name]['purpose']} (not built yet)" for name in not_built_commands()
    ]
    return "Named by the specification, not built yet:\n" + "\n".join(lines) + "\n" if lines else ""


def not_built_page(name: str) -> str:
    """The help page ``dev-org <name> --help`` prints for a command not built yet (CLI-R32).

    The command has no parser of its own, so the page is its written purpose
    with the mark, its usage, then its examples, exit codes and see-also.
    """
    parts = [
        f"{_COMMAND_HELP[name]['purpose']} (not built yet)",
        f"usage: dev-org {name}",
        examples_block(name),
        _closing(name),
    ]
    return "\n\n".join(part for part in parts if part)


def exit_codes(name: str) -> tuple[tuple[int, str], ...]:
    """Each exit code ``name`` can answer with and its meaning, as its help says them.

    A command with no codes of its own gets the ones every command shares.
    """
    own = _COMMAND_HELP.get(name, {}).get("exit") or _OWN_EXIT_CODES.get(name)
    return cast("tuple[tuple[int, str], ...]", own) if own else _SHARED_EXIT_CODES


def shared_exit_codes_help(name: str = "") -> str:
    """The sentence that names the exit codes of ``name``, or the shared ones, broken to fit a help page."""
    named = ", ".join(f"{code} {meaning}" for code, meaning in exit_codes(name))
    return textwrap.fill(f"Exit codes: {named}.", width=74)


#: The most sentences a help page says between its usage and its examples.
MOST_SENTENCES = 3

#: Where one sentence ends: a full stop, question or exclamation mark before a
#: space or the end of the text.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def sentences(text: str) -> list[str]:
    """The sentences of ``text``, its line breaks read as spaces."""
    joined = " ".join(text.split())
    return [part for part in _SENTENCE_END.split(joined) if part]


@dataclass(frozen=True)
class PageWords:
    """The written parts of one command's help page, each ready to print.

    The parser adds the usage line after the purpose and its options after
    the examples, so the page stands in the CLI-R29 order.
    """

    purpose: str
    summary: str
    examples: str
    closing: str


def page_words(name: str, purpose: str, docstring: str) -> PageWords:
    """The words of ``name``'s help page: ``purpose`` unless one is written here.

    The summary is the first paragraph of the handler's ``docstring``, cut to
    at most three sentences.
    """
    purpose = str(_COMMAND_HELP.get(name, {}).get("purpose") or purpose)
    first = plain_words(docstring).strip().split("\n\n", 1)[0]
    said = [line for line in sentences(first) if not _same_words(line, purpose)]
    summary = " ".join(said[:MOST_SENTENCES])
    return PageWords(purpose, summary, examples_block(name), _closing(name))


def _same_words(sentence: str, purpose: str) -> bool:
    """Whether ``sentence`` only repeats ``purpose``, its case and full stop aside."""
    return sentence.rstrip(".").casefold() == purpose.rstrip(".").casefold()


def _shown(name: str) -> Shown:
    """The examples and see-also commands of ``name``: from its written block, else from the shared table."""
    written = _COMMAND_HELP.get(name)
    if written is None:
        return SHOWN.get(name, Shown((), ()))
    return Shown(_strings(written.get("examples")), _strings(written.get("see_also")))


def examples_block(name: str) -> str:
    """The examples part of ``name``'s help, or empty when none is written."""
    examples = _shown(name).examples
    return "\n".join(["Examples", *(f"  {example}" for example in examples)]) if examples else ""


def _closing(name: str) -> str:
    """The exit codes of ``name``, then the commands to see also when it names any."""
    lines = [shared_exit_codes_help(name)]
    see_also = _shown(name).see_also
    if see_also:
        lines.append("See also: " + ", ".join(see_also))
    return "\n".join(lines)


#: The title argparse gives the options, as the part CLI-R29 names it.
_TITLES = {"options": "Options"}


def ordered_page(parser: argparse.ArgumentParser, words: PageWords) -> str:
    """``parser``'s help page with its parts in the CLI-R29 order.

    Purpose, usage, the summary, examples, options, exit codes, see also.
    """
    formatter = parser._get_formatter()
    formatter.add_text(words.purpose)
    formatter.add_usage(parser.usage, parser._actions, parser._mutually_exclusive_groups)
    formatter.add_text(words.summary)
    formatter.add_text(words.examples)
    for group in parser._action_groups:
        formatter.start_section(_TITLES.get(str(group.title), group.title))
        formatter.add_text(group.description)
        formatter.add_arguments(group._group_actions)
        formatter.end_section()
    formatter.add_text(words.closing)
    return formatter.format_help()


#: One reference a help page must not show a user: an issue, an epic, or a
#: decision record or rule the code came with.
_REFERENCE = r"(?:(?:issue|epic)\s+)?(?:t-GH-\d+|#\d+(?:-AC\d+)?|[A-Z]+(?:-[A-Z]+)*-?\d+)"

#: A bracket that holds nothing but such references, with the space before it.
_CITATION = re.compile(rf"\s*\(\s*{_REFERENCE}(?:\s*[,;]\s*{_REFERENCE})*\s*\)")


def plain_words(text: str) -> str:
    """``text`` without the bracketed issue citations a user cannot act on.

    A command's description is its handler's docstring, written for the next
    developer: ``(t-GH-209)`` or ``(issue #97)`` there names where it came
    from. The help page keeps the sentence and drops the bracket (P8).
    """
    return _CITATION.sub("", text)


def _strings(value: object) -> tuple[str, ...]:
    """A stored tuple of strings, or the empty tuple when the value is not one."""
    return tuple(cast("Iterable[str]", value)) if value else ()


__all__ = [
    "MOST_SENTENCES",
    "REPORTS",
    "PageWords",
    "examples_block",
    "exit_codes",
    "not_built",
    "not_built_block",
    "not_built_commands",
    "not_built_page",
    "old_name_warning",
    "old_option_warning",
    "ordered_page",
    "page_words",
    "plain_words",
    "sentences",
    "shared_exit_codes_help",
]
