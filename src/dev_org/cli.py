"""Command line for dev-org.

The parser and dispatch are the CLI's only responsibility. Each command's
argument handling lives in its own module under :mod:`dev_org.commands`, and
the use cases those commands drive live in :mod:`dev_org.service` (issue
t-GH-267). This module is the composition root that binds the two, and it
keeps the historical ``dev_org.cli`` names importable for callers and tests.
"""

from __future__ import annotations

import argparse
import difflib
import os
import re
import shlex
import sys
import types
from typing import TYPE_CHECKING, Any, NoReturn, cast

from dev_org import _version as _ver
from dev_org import board_wiring as _board_wiring
from dev_org import cli_shell
from dev_org import delivery_wiring as _delivery_wiring
from dev_org import engine_facts as _engine_facts
from dev_org import look_wiring as _look_wiring
from dev_org import service as _service
from dev_org.command_options import COMMAND_OPTIONS, Option
from dev_org.commands import answer as _answer
from dev_org.commands import api as _api
from dev_org.commands import approve as _approve
from dev_org.commands import attach as _attach
from dev_org.commands import audit as _audit
from dev_org.commands import backlog_history as _backlog_history
from dev_org.commands import backup as _backup
from dev_org.commands import check as _check
from dev_org.commands import commands as _commands
from dev_org.commands import compare as _compare
from dev_org.commands import completion as _completion
from dev_org.commands import cooperate as _cooperate
from dev_org.commands import coverage as _coverage
from dev_org.commands import deliver as _deliver
from dev_org.commands import deploy as _deploy
from dev_org.commands import diagnose as _diagnose
from dev_org.commands import docs_owners as _docs_owners
from dev_org.commands import doctor as _doctor
from dev_org.commands import epics_file as _epics_file
from dev_org.commands import flow as _flow
from dev_org.commands import follow as _follow
from dev_org.commands import graph as _graph
from dev_org.commands import health as _health
from dev_org.commands import help as _help
from dev_org.commands import inbox as _inbox
from dev_org.commands import init as _init
from dev_org.commands import interrupt as _interrupt
from dev_org.commands import issue_check as _issue_check
from dev_org.commands import issue_edit as _issue_edit
from dev_org.commands import iteration_wiring as _iteration_wiring
from dev_org.commands import knowledge as _knowledge
from dev_org.commands import lessons as _lessons
from dev_org.commands import log as _log
from dev_org.commands import login as _login
from dev_org.commands import lookup as _lookup
from dev_org.commands import losses as _losses
from dev_org.commands import merge as _merge
from dev_org.commands import message as _message
from dev_org.commands import model as _model
from dev_org.commands import modules as _modules
from dev_org.commands import move as _move
from dev_org.commands import needs as _needs
from dev_org.commands import next as _next
from dev_org.commands import node as _node
from dev_org.commands import places as _places
from dev_org.commands import project as _project
from dev_org.commands import quality as _quality
from dev_org.commands import ready_check as _ready_check
from dev_org.commands import reconstruct as _reconstruct
from dev_org.commands import restart as _restart
from dev_org.commands import roles as _roles
from dev_org.commands import sandbox as _sandbox
from dev_org.commands import scenario as _scenario
from dev_org.commands import send as _send
from dev_org.commands import session as _session
from dev_org.commands import sessions as _sessions
from dev_org.commands import set_aside as _set_aside
from dev_org.commands import show as _show
from dev_org.commands import spec_check as _spec_check
from dev_org.commands import start as _start
from dev_org.commands import stats as _stats
from dev_org.commands import status as _status
from dev_org.commands import steer as _steer
from dev_org.commands import stop as _stop
from dev_org.commands import tests_owners as _tests_owners
from dev_org.commands import thread as _thread
from dev_org.commands import tmux as _tmux
from dev_org.commands import transcript as _transcript
from dev_org.commands import update as _update
from dev_org.commands import upgrade as _upgrade
from dev_org.commands import who as _who
from dev_org.commands import wiring as _wiring
from dev_org.commands import work as _work
from dev_org.commands import workload as _workload
from dev_org.commands.flow_lessons import FlowLessonParts
from dev_org.commands.learning_wiring import LearningParts
from dev_org.commands.merge import MergeParts, PullRequestReader
from dev_org.commands.work_groom import GroomParts
from dev_org.completion import COMMAND_HELP
from dev_org.core.adapter_contracts.engine import ATTEMPT_ENV
from dev_org.core.merge import make_merge_policy
from dev_org.loop_wiring import merge_gateway as _merge_gateway
from dev_org.loop_wiring.groom_split import SPLIT_STEPS, TimedHolds
from dev_org.loop_wiring.kept_partial import GitKeptPartial
from dev_org.loop_wiring.stopped_step import BoardStopped
from dev_org.loop_wiring.timed_gateway import TimedGateway
from dev_org.loop_wiring.trace_lines import TraceLines
from dev_org.policy.owner_only import COMMAND_CLASSES
from dev_org.sinks.engine_refusal import journal_engine_refusal
from dev_org.tui import command as _top

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.commands.learning_wiring import LessonHost
    from dev_org.commands.work_groom import GroomedBoard
    from dev_org.core.merge import MergeGateway
    from dev_org.core.merge_door import MergeFront
    from dev_org.core.stopped_groom import ReadStopped, WriteStopped

#: The command ``dev-org`` runs when it is typed alone (CLI-R2).
DEFAULT_COMMAND = "status"

#: Every verb this command has. The documentation test requires each one to
#: appear in a worked example, so a verb cannot be added without one.
COMMANDS: tuple[str, ...] = (
    "answer",
    "approve",
    "attach",
    "audit",
    "backup",
    "backlog",
    "check",
    "commands",
    "compare",
    "completion",
    "cooperate",
    "coverage",
    "deliver",
    "deploy",
    "diagnose",
    "docs",
    "doctor",
    "follow",
    "flow",
    "graph",
    "health",
    "import",
    "init",
    "api",
    "inbox",
    "interrupt",
    "issue",
    "issue-check",
    "issue-size",
    "iteration",
    "knowledge",
    "lessons",
    "losses",
    "log",
    "login",
    "lookup",
    "merge",
    "message",
    "model",
    "modules",
    "move",
    "who",
    "tests",
    "needs",
    "next",
    "node",
    "places",
    "project",
    "epics-file",
    "quality",
    "stats",
    "reconstruct",
    "ready-check",
    "restart",
    "roles",
    "sandbox",
    "scenario",
    "session",
    "sessions",
    "send",
    "set-aside",
    "show",
    "spec-check",
    "start",
    "status",
    "steer",
    "stop",
    "top",
    "thread",
    "tmux",
    "transcript",
    "update",
    "upgrade",
    "work",
    "workload",
)

#: command name -> the handler that runs it; shared by dispatch and by the
#: per-command help descriptions build_parser attaches.
_HANDLER: dict[str, Callable[[argparse.Namespace], int]] = {
    "answer": _answer.answer,
    "approve": _approve.approve,
    "attach": _attach.attach,
    "audit": _audit.audit,
    "backup": _backup.backup,
    "backlog": _backlog_history.backlog_command,
    "check": _check.check,
    "commands": _commands.commands_cmd,
    "compare": _compare.compare,
    "completion": _completion.completion,
    "cooperate": _cooperate.cooperate,
    "coverage": _coverage.coverage,
    "deliver": _deliver.deliver,
    "deploy": _deploy.deploy,
    "diagnose": _diagnose.diagnose_cmd,
    "docs": _docs_owners.docs,
    "doctor": _doctor.doctor,
    "follow": _follow.follow,
    "flow": _flow.flow,
    "graph": _graph.graph,
    "health": _health.health,
    "import": _backup.import_tasks,
    "init": _init.init,
    "api": _api.api,
    "inbox": _inbox.inbox,
    "interrupt": _interrupt.interrupt,
    "issue": _issue_edit.issue,
    "issue-check": _issue_check.issue_check,
    "issue-size": _issue_check.issue_size,
    "iteration": _iteration_wiring.iteration,
    "knowledge": _knowledge.knowledge,
    "lessons": _lessons.lessons,
    "losses": _losses.losses,
    "log": _log.log,
    "login": _login.login,
    "lookup": _lookup.lookup,
    "merge": _merge.merge,
    "message": _message.message,
    "model": _model.model,
    "modules": _modules.modules,
    "move": _move.move,
    "who": _who.who,
    "tests": _tests_owners.tests_command,
    "needs": _needs.needs,
    "next": _next.next_cmd,
    "node": _node.node,
    "places": _places.places,
    "project": _project.project,
    "epics-file": _epics_file.epics_file,
    "quality": _quality.quality_command,
    "stats": _stats.stats,
    "reconstruct": _reconstruct.reconstruct,
    "ready-check": _ready_check.ready_check,
    "restart": _restart.restart,
    "roles": _roles.roles_cmd,
    "sandbox": _sandbox.sandbox,
    "scenario": _scenario.scenario,
    "session": _session.session,
    "sessions": _sessions.sessions_cmd,
    "send": _send.send,
    "set-aside": _set_aside.set_aside,
    "show": _show.show,
    "spec-check": _spec_check.spec_check,
    "start": _start.start,
    "status": _status.status,
    "steer": _steer.steer,
    "stop": _stop.stop,
    "top": _top.top,
    "thread": _thread.thread,
    "tmux": _tmux.tmux,
    "transcript": _transcript.transcript,
    "update": _update.update,
    "upgrade": _upgrade.upgrade,
    "work": _work.work,
    "workload": _workload.workload,
}

#: Historical command entry points. They remain on ``dev_org.cli`` because
#: callers and tests invoke them directly; each is now implemented by its own
#: command module.
answer = _answer.answer
approve = _approve.approve
attach = _attach.attach
audit = _audit.audit
backup = _backup.backup
check = _check.check
compare = _compare.compare
completion = _completion.completion
cooperate = _cooperate.cooperate
coverage = _coverage.coverage
deliver = _deliver.deliver
doctor = _doctor.doctor
follow = _follow.follow
flow = _flow.flow
health = _health.health
init = _init.init
inbox = _inbox.inbox
interrupt = _interrupt.interrupt
issue_check = _issue_check.issue_check
ready_check = _ready_check.ready_check
knowledge = _knowledge.knowledge
log = _log.log
login = _login.login
message = _message.message
model = _model.model
needs = _needs.needs
next_cmd = _next.next_cmd
node = _node.node
places = _places.places
stats = _stats.stats
reconstruct = _reconstruct.reconstruct
restart = _restart.restart
roles_cmd = _roles.roles_cmd
sandbox = _sandbox.sandbox
session = _session.session
sessions_cmd = _sessions.sessions_cmd
send = _send.send
show = _show.show
start = _start.start
status = _status.status
steer = _steer.steer
stop = _stop.stop
top = _top.top
thread = _thread.thread
tmux = _tmux.tmux
update = _update.update
work = _work.work
workload = _workload.workload


#: The modules whose names ``dev_org.cli`` still offers: the service, and the
#: delivery wiring that holds the engine run's seams (issue #4869).
_OWNERS = (_service, _delivery_wiring)


def _reexport_service() -> None:
    """Keep the historical ``dev_org.cli`` helper surface importable.

    The use cases moved to :mod:`dev_org.service`; callers and tests still
    reach them as ``dev_org.cli.<name>``. Copy the service names that do not
    collide with this module's own parser/dispatch names.
    """
    for owner in _OWNERS:
        for name in dir(owner):
            if not name.startswith("__"):
                globals().setdefault(name, getattr(owner, name))


# The idle groom step's parts, built here so the work command knows only their shapes (issue #3322).
def _groom_stopped(
    board: Callable[[], GroomedBoard], root: Path, strongest: str
) -> tuple[ReadStopped, WriteStopped]:
    """The stopped-issue reader and writer on a board opened lazily, in the checkout ``root``."""
    stopped = BoardStopped(board, root, strongest)
    return stopped.read_stopped, stopped.write_stopped


GROOM_PARTS = GroomParts(
    proposer=lambda board: _engine_facts.GroomProposer(board, _engine_facts.claude_print, split=SPLIT_STEPS),
    timed_holds=TimedHolds,
    kept_partial=GitKeptPartial,
    stopped=_groom_stopped,
)

# The flow response's board, opened here so the flow lessons know only its shape (issue #3322).
FLOW_LESSON_PARTS = FlowLessonParts(board=_merge_gateway.merge_adapter)


def _lesson_gateway(host: LessonHost) -> MergeGateway:
    """The gateway that arms a lesson's auto-merge on ``host`` under the merge policy."""
    return TimedGateway(board=host, git=host, merge=host, policy=make_merge_policy(), ownership=lambda: True)


# The learning step's trace reader and gateway, built here so it knows only their shapes (issue #3322).
LEARNING_PARTS = LearningParts(trace_lines=TraceLines, gateway=_lesson_gateway)

# The merge command's door to GitHub, built here so the command knows only its shape (issue #3322).
# The GitHub adapter reads like the merge command's reader; the door's type parameter is invariant.
MERGE_PARTS = MergeParts(
    front=cast(
        "MergeFront[PullRequestReader]", _merge_gateway.merge_front(gateway_type=_board_wiring.GatewayService)
    )
)


_reexport_service()
del _reexport_service
# The program is put together here: hand the commands the delivery wiring (issue #5403)
# and the attempt parts (issue #5427).
_wiring.hand_in(_delivery_wiring)
_wiring.hand_in_attempt_parts(_look_wiring.ATTEMPT_PARTS)
_wiring.hand_in_groom_parts(GROOM_PARTS)
_wiring.hand_in_flow_lesson_parts(FLOW_LESSON_PARTS)
_wiring.hand_in_learning_parts(LEARNING_PARTS)
_wiring.hand_in_merge_parts(MERGE_PARTS)


def _refuse_inside_engine(command: str, *, again: str | None = None, reads_only: bool = False) -> None:
    """Refuse a steer or decide command an engine runs, and log the refusal (DEL-R23, LOG-R28)."""
    try:
        cli_shell.refuse_inside_engine(command, again=again, reads_only=reads_only)
    except cli_shell.CliError as error:
        journal_engine_refusal(
            os.environ.get(ATTEMPT_ENV, ""), why=error.why or "", next_step=error.next or ""
        )
        raise


class _Parser(argparse.ArgumentParser):
    """argparse that speaks the shell's error shape (CLI-R7) and exit code 2.

    argparse's own error ends the process with a two-line usage message on
    stderr. A typed-wrong command is one of the six answers (CLI-R6), so it
    is raised as :class:`~dev_org.cli_shell.CliError` and rendered like every
    other error. An unknown command also names the nearest one, as CLI-E13
    shows. A command's page prints its parts in the CLI-R29 order.
    """

    page: _help.PageWords | None = None

    def format_help(self) -> str:
        return super().format_help() if self.page is None else _help.ordered_page(self, self.page)

    def error(self, message: str) -> NoReturn:
        match = _INVALID_COMMAND.search(message)
        if match:
            typed = match.group(1)
            if typed in COMMAND_CLASSES:
                # A classed command not built yet, such as `say`, still refuses an engine (exit 4).
                _refuse_inside_engine(typed)
            nearest = difflib.get_close_matches(typed, COMMANDS, n=1)
            said = f'there is no command "{typed}"'
            why = f'the nearest command is "{nearest[0]}"' if nearest else None
            step = f"dev-org {nearest[0]}" if nearest else "dev-org --help"
            raise cli_shell.usage(said, why=why, next_step=step)
        raise cli_shell.usage(message, next_step="dev-org --help")


#: The one argparse message that is about the command word itself. An option's
#: own invalid choice ("argument shell: ...") is a different thing and keeps
#: argparse's words.
_INVALID_COMMAND = re.compile(r"^argument <command>: invalid choice: '([^']+)'")


def build_parser() -> argparse.ArgumentParser:
    """The dev-org argument parser: one subparser per command (t-GH-202).

    Every command is its own submapping with only its own options, so
    ``dev-org --help`` lists the commands and ``dev-org <command> --help``
    shows that command's options alone — the surface a newcomer explores. The
    epilog turns that surface into the everyday workflows by naming, for each
    workflow stage, the command that reaches it.
    """
    parser = _Parser(
        prog="dev-org",
        description=_help.plain_words(__doc__ or ""),
        epilog=_workflow_epilog(),
        formatter_class=cli_shell.HelpFormatter,
    )
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    subparsers = parser.add_subparsers(dest="command", title="commands", metavar="<command>")
    for name in COMMANDS:
        help_text = _subcommand_help(name)
        subparser = subparsers.add_parser(name, help=help_text, formatter_class=cli_shell.HelpFormatter)
        subparser.page = _help.page_words(name, help_text, _HANDLER[name].__doc__ or help_text)
        _positionals(subparser, name)
        for option in COMMAND_OPTIONS[name]:
            _add_option(subparser, option)
        if name == "commands":
            # The command describes the parser it was parsed by (issue #280).
            subparser.set_defaults(root_parser=parser)
    return parser


#: The one line every help text carries about exit codes (CLI-R6, P7): each
#: code means one thing on every command, so a script can act on it alone.
EXIT_CODES_HELP = _help.shared_exit_codes_help()


def _subcommand_help(name: str) -> str:
    """One command's line in the command list, with the not-built mark (CLI-R32)."""
    help_text = COMMAND_HELP[name]
    return f"{help_text} (not built yet)" if _help.not_built(name) else help_text


#: The positionals each command takes, as ``(dest, argparse kwargs)`` — one
#: tuple per command, or a list of them for a command that takes more than one
#: (``answer`` takes the issue number and then the text, CLI-R1). A command not
#: listed takes no positional; ``show`` and ``transcript`` share the issue
#: number positional (CLI-R1).
_POSITIONALS: dict[str, tuple[str, dict[str, Any]] | list[tuple[str, dict[str, Any]]]] = {
    "diagnose": (
        "what",
        {
            "nargs": "?",
            "choices": ("flow",),
            "default": "flow",
            "help": "what to diagnose: flow, why merges fell",
        },
    ),
    "completion": (
        "shell",
        {
            "nargs": "?",
            "choices": ("bash", "zsh"),
            "default": "bash",
            "help": "the shell to print a completion script for (default bash)",
        },
    ),
    "docs": (
        "action",
        {
            "nargs": "?",
            "choices": ("owners",),
            "default": "owners",
            "help": "owners (default): who owns what",
        },
    ),
    "modules": (
        "folder",
        {"nargs": "?", "default": None, "help": "a folder whose files to list, each with its first sentence"},
    ),
    "who": (
        "target",
        {"nargs": "?", "default": ".", "help": "a path, or an issue whose expected files to look up"},
    ),
    "tests": (
        "verb",
        {"nargs": "?", "choices": ("owners",), "default": "owners", "help": "owners: the owner of each test"},
    ),
    "move": [
        ("source", {"nargs": "?", "help": "the module the symbol is in, as a path"}),
        ("name", {"nargs": "?", "help": "the function, class or variable to move"}),
        ("target", {"nargs": "?", "help": "the module to move it to, as a path"}),
    ],
    "knowledge": (
        "action",
        {
            "nargs": "?",
            "choices": ("share", "query"),
            "default": "query",
            "help": "share a record or query the memory (default query)",
        },
    ),
    "import": ("file", {"nargs": "?", "help": "the dev-org.work.v2 file an export wrote"}),
    "backlog": [
        (
            "action",
            {
                "nargs": "?",
                "choices": ("show", "diff", "edit", "import"),
                "default": "show",
                "help": "show: print one entry from the newest backlog backup; "
                "diff: name each open issue whose stored task differs; "
                "edit: change a task on the board and in the store; "
                "import: copy every GitHub issue and its comments into the store, "
                "or read an export file named by --file into an empty store",
            },
        ),
        ("number", {"nargs": "?", "help": "the number of the issue or pull request to show or edit"}),
    ],
    "sandbox": (
        "action",
        {
            "nargs": "?",
            "choices": ("run",),
            "default": "run",
            "help": "run: one job in a rented room, with its result brought home (default run)",
        },
    ),
    "scenario": (
        "action",
        {
            "nargs": "?",
            "choices": ("reset", "run"),
            "default": "reset",
            "help": "reset: bring a test project back to its start; run: reset, loop, report (default reset)",
        },
    ),
    "sessions": (
        "verb",
        {
            "nargs": "?",
            "choices": ("register", "revoke", "list"),
            "help": "register, revoke, or list client sessions (default list)",
        },
    ),
    "deploy": (
        "host",
        {"nargs": "?", "help": "the machine to deploy to, as ssh reaches it: a host name or user@address"},
    ),
    # A bare ``dev-org deliver 17`` is the form every next step prints; the
    # suppressed default leaves ``--issue 17`` its own value when it is absent.
    "deliver": ("issue", {"nargs": "?", "default": argparse.SUPPRESS, "help": "the issue number to deliver"}),
    "api": ("action", {"nargs": "?", "help": "serve: listen on the local API socket (hub only)"}),
    "ready-check": ("issue", {"nargs": "?", "help": "the issue number whose readiness to report"}),
    "issue": [
        ("action", {"nargs": "?", "choices": ("edit", "create"), "help": "edit a body, or create an issue"}),
        ("number", {"nargs": "?", "help": "the issue number whose body to replace"}),
    ],
    "issue-check": ("issue", {"nargs": "?", "help": "the issue number whose grammar to check"}),
    "show": ("issue", {"nargs": "?", "help": "the issue number to show or read"}),
    "transcript": ("issue", {"nargs": "?", "help": "the issue number to show or read"}),
    "follow": (
        "issue",
        {"nargs": "?", "help": "the issue to wait on with --until <state>"},
    ),
    "log": (
        "issue",
        {"nargs": "?", "help": "the issue number whose events to show (the whole log when absent)"},
    ),
    "lookup": [
        (
            "kind",
            {
                "nargs": "?",
                "choices": ("issue", "pr"),
                "default": "issue",
                "help": "issue or pr: which kind of task to read from dev-org's own copy",
            },
        ),
        ("number", {"nargs": "?", "help": "the number of the issue or pull request to read"}),
    ],
    "login": (
        "client",
        {
            "nargs": "?",
            "choices": ("voice",),
            "default": "voice",
            "help": "the client to sign in (only voice is built)",
        },
    ),
    "approve": ("issue", {"nargs": "?", "help": "the issue number whose newest split proposal to carry out"}),
    "attach": ("issue", {"nargs": "?", "help": "the issue number whose delivery window to show"}),
    # ``answer`` takes the issue number and then the answer text (CLI-R1): the
    # words after the issue, joined with one space.
    "answer": [
        ("issue", {"nargs": "?", "help": "the issue number whose question to answer"}),
        ("words", {"nargs": "*", "help": "your answer (CLI-R1)"}),
    ],
    "stop": ("issue", {"nargs": "?", "help": "the issue number whose running attempt to end"}),
    "iteration": [
        (
            "verb",
            {
                "nargs": "?",
                "choices": ("report",),
                "default": "report",
                "help": "report: print the iteration's report, writing nothing",
            },
        ),
        ("number", {"nargs": "?", "help": "the iteration's number, as in its milestone Iteration <n>"}),
    ],
    "inbox": [
        (
            "verb",
            {
                "nargs": "?",
                "choices": ("accept",),
                "help": "accept: take an edited issue from outside as it reads now",
            },
        ),
        ("issue", {"nargs": "?", "type": int, "help": "the issue number to accept"}),
    ],
    "epics-file": ("file", {"nargs": "?", "help": "the Markdown file with one ## Epic: heading per epic"}),
    "project": (
        "verb",
        {
            "nargs": "?",
            "choices": ("requirements",),
            "default": "requirements",
            "help": "requirements: list each requirement of the specification no epic names",
        },
    ),
}


def _positionals(parser: argparse.ArgumentParser, name: str) -> None:
    """Add the positional arguments each command takes, where it takes any."""
    entry = _POSITIONALS.get(name)
    if entry is None:
        return
    entries = entry if isinstance(entry, list) else [entry]
    for dest, kwargs in entries:
        parser.add_argument(dest, **kwargs)


def _add_option(parser: argparse.ArgumentParser, option: Option) -> None:
    """Add one table option to a parser, translating its kind to argparse."""
    kwargs: dict[str, Any] = {"help": option.help}
    if option.action == "store_true":
        kwargs["action"] = "store_true"
    elif option.action == "append":
        kwargs["action"] = "append"
    elif option.kind == "optional":
        kwargs.update(nargs="?", const="", default=None)
    else:
        kwargs["default"] = option.default() if callable(option.default) else option.default
        if option.kind == "float":
            kwargs["type"] = float
    if option.dest:
        kwargs["dest"] = option.dest
    parser.add_argument(*option.flags, **kwargs)


def _workflow_epilog() -> str:
    """The help epilog: how a newcomer reaches each everyday workflow stage."""
    return (
        "Common workflows:\n"
        "  pick    dev-org work --dry-run        (dry run: the shape of the choice)\n"
        "  pick    dev-org work                  (choose the next clear issue and deliver it)\n"
        "  watch   dev-org follow                (live event stream)\n"
        "  wait    dev-org follow --json --until merged 13  (ends when issue 13 merges)\n"
        "  watch   dev-org tmux                  (work view as a tmux group)\n"
        '  steer   dev-org steer --task t-GH-77 --text "..."   (into a live delivery)\n'
        "  review  dev-org session --task t-GH-77  (read a delivery's transcript)\n"
        "  review  dev-org follow --task t-GH-77  (that delivery's distinct steps)\n"
        "  merge   the delivery opens its own pull request; merge it on the board\n"
        f"Reports and administration: {_help.REPORTS}\n"
        "Completion:\n"
        '  bash   eval "$(dev-org completion bash)"   (add to ~/.bashrc)\n'
        "  zsh    source <(dev-org completion zsh)    (add to ~/.zshrc)\n"
        f"{EXIT_CODES_HELP}"
    )


def _print_version() -> None:
    """``dev-org --version`` prints ``dev-org <version>`` (CLI-R29, CLI-E11)."""
    cli_shell.result(f"dev-org {_ver.__version__}")


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and dispatch. Returns one of the six exit codes."""
    try:
        parser = build_parser()
        args = parser.parse_args(argv)
        if getattr(args, "version", False):
            _print_version()
            return int(cli_shell.Exit.OK)
        if args.command is None:
            # The same namespace `dev-org status` gets, so the two can never
            # drift apart (CLI-R2).
            args = parser.parse_args([DEFAULT_COMMAND])
        handler = _HANDLER.get(args.command)
        if handler is None:
            raise cli_shell.not_built(args.command)
        # An engine never decides for the operator (issue #1252); `merge --status` only reads.
        _refuse_inside_engine(
            args.command,
            again=shlex.join(["dev-org", *(sys.argv[1:] if argv is None else argv)]),
            reads_only=args.command == "merge" and args.status is True,
        )
        return int(cli_shell.run(handler, args))
    except cli_shell.CliError as error:
        cli_shell.render_error(error)
        return int(error.exit)
    except BrokenPipeError:
        # A reader such as `head` closed stdout: end at once, quietly (CLI-R5).
        cli_shell.end_on_closed_stdout()
        return int(cli_shell.Exit.OK)


class _CliCompatModule(types.ModuleType):
    """Forward writes to the historical ``dev_org.cli`` helper surface.

    The use cases moved to :mod:`dev_org.service` (issue t-GH-267), but
    callers and tests patch helpers on ``dev_org.cli``. A write or delete of a
    name the service or the delivery wiring owns is mirrored there, so the command modules, which
    call the service, see the patched helper. The CLI module itself remains
    the composition root; nothing imports it.
    """

    def __setattr__(self, name: str, value: object) -> None:
        for owner in _OWNERS:
            if name in owner.__dict__:
                setattr(owner, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        for owner in _OWNERS:
            if name in owner.__dict__:
                delattr(owner, name)
        super().__delattr__(name)


sys.modules[__name__].__class__ = _CliCompatModule


if __name__ == "__main__":
    sys.exit(main())
