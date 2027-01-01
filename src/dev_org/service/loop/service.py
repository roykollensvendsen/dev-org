"""Application use cases shared by the command, REST, and MCP entries.

The entry use cases shared by the REST and MCP inbound entries (A77) live in
:class:`EntryService`. The command-line use cases live below it: the command
modules under :mod:`dev_org.entries.commands` are thin argument/printing adapters over
these functions, so the same delivery, observation, and communication logic is
available to any entry without importing the CLI (issue t-GH-267).

This is a top-level composition root (same position as the CLI and the MCP
server, ADR-DEV-013): it wires core use cases, policy, and state together, and
nothing under a layer imports it back, so the module graph stays acyclic.
"""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING

import psycopg

from dev_org.core.board.issues.work_view import WorkView
from dev_org.core.run.sessions.comm import SessionComms, UnknownRoleError
from dev_org.core.run.sessions.message_channel import MessageChannel
from dev_org.core.run.sessions.session_registry import SessionRegistry
from dev_org.core.run.sessions.tmux import DEVORG_TMUX_SERVER, TmuxSessions
from dev_org.foundation.state import trace_file as _trace_file
from dev_org.foundation.state.pg.pg_store import PostgresStore
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_records.trace import (
    RawTraceTail,
    iter_trace,
    load_trace,
    read_trace_records,
    records_of,
)
from dev_org.foundation.support.knowledge.memory import KnowledgeProposal, ScopeRefusedError
from dev_org.foundation.support.profile import (
    ProfileError,
    hub_credentialed,
    resolve_profile,
)
from dev_org.model.board.board import (
    BoardIssue,
    eligible,
    pick,
    slice_reasons,
)
from dev_org.model.board.board_states import BoardKeeper, IssueFacts
from dev_org.model.board.board_states import stamp as board_stamp
from dev_org.model.board.checkout_status import CheckoutStatus
from dev_org.model.contracts.delivery_error import DeliveryError, DeliveryRefusedError
from dev_org.service import settings
from dev_org.service.hosts import board_wiring as _board_wiring
from dev_org.service.hosts.hub_store import open_hub_store
from dev_org.service.journal.follow import watch as _follow_watch
from dev_org.service.journal.follow.watch import durable_events
from dev_org.service.loop import cli_errors
from dev_org.service.loop.entry_service import EntryRecords, EntryService
from dev_org.service.loop.loop_control import start_loop, stop_loop

# The follow view reads the hub's events read-only; the joining part picks the store.
_follow_watch.EVENT_LOG = functools.partial(PostgresStore, read_only=True)

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Set as AbstractSet


#: The loop's board reads, under the names they had here before they moved to
#: the board wiring (issues #1867, #3850); commands and tests not yet moved
#: still reach them so. The wiring, not the service, builds each one.
_gh = _board_wiring.gh
_ensure_loop_labels = _board_wiring.ensure_loop_labels
_fetch_open_issues = _board_wiring.fetch_open_issues
_open_prs = _board_wiring.open_prs
_closed_dependency_states = _board_wiring.closed_dependency_states
_fetch_local_issues = _board_wiring.fetch_local_issues
_branch_issue_number = _board_wiring.branch_issue_number

#: dev-org's own config folder, read from the settings (issue #1038); the
#: follow cursor and trace below live in it.
CONFIG_DIR = settings.CONFIG_DIR


#: The check's hook installer, built by the board wiring (issue #4108).
_install_hooks = _board_wiring.install_hooks

_merge_trace_back = _trace_file.merge_back  # the check's merge-back (issue #2076)


def status_board() -> Callable[[str], list[BoardIssue]]:
    """The board reader ``dev-org status`` and ``health`` hand the core's status door (issue #3519).

    It reads GitHub as the App, or the file-backed board for ``local:<dir>``.
    """
    return _fetch_open_issues


def closed_states_reader() -> Callable[[str, AbstractSet[str]], dict[str, str]]:
    """The dependency-state reader ``dev-org ready-check`` hands the board door; the wiring builds it."""
    return _board_wiring.closed_states_reader()


def expert_lines_reader() -> Callable[[str, str], dict[str, int]]:
    """The expert line reader ``dev-org ready-check`` hands the board door (issue #3531)."""
    return _board_wiring.expert_lines_reader()


def _work_dry_run(repo: str) -> int:
    """Show what the next delivery would be, without delivering anything.

    Reads the board and runs the loop's own selection, then prints the chosen
    issue — this is how an operator checks the intended order before
    starting the loop (HANDOVER §1; issue #254). The selection is the loop's
    ``pick`` (through ``slice_reasons``), never the weaker ``select``: a
    body that does not follow the slice grammar is refused exactly as the
    loop refuses it, and its grammar reason stays in the dry-run output, so
    the dry run and the loop cannot disagree about what is eligible
    (2026-12-09: a dry run named issues ``pick`` refused all day). When the
    board cannot be read (no GitHub token in CI, for example), it says so
    plainly instead of pretending, so the documented output stays
    deterministic, and exits with code 3: a command that needs the board
    never pretends to have read it (BOARD-R39, CLI-R18).
    """
    try:
        issues = _board_wiring.fetch_open_issues(repo)
    except DeliveryError as error:
        del error  # the reason is variable; the documented line stays fixed
        print(  # noqa: T201
            "dev-org work: would read the board and deliver the next eligible issue; board unreachable here."
        )
        print("dev-org work: dry run, no PR opened.")  # noqa: T201
        return 3
    chosen = pick(issues)
    if chosen is not None:
        print(f"dev-org work: would deliver #{chosen.external_id} [{chosen.title}]")  # noqa: T201
        # The loop's grammar refuses the rest; their reasons are the truth a
        # fresh view must read, so a disagreeing body keeps its reason here.
        for issue in issues:
            if issue.external_id == chosen.external_id:
                continue
            reasons = slice_reasons(issue, issues)
            if reasons:
                print(f"  #{issue.external_id}: " + "; ".join(reasons))  # noqa: T201
        print("dev-org work: dry run, no PR opened.")  # noqa: T201
        return 0
    print("dev-org work: dry run — no clear eligible issue to deliver right now.")  # noqa: T201
    for issue in issues:
        reasons = slice_reasons(issue, issues)
        if reasons:
            print(f"  #{issue.external_id}: " + "; ".join(reasons))  # noqa: T201
    print("dev-org work: dry run, no PR opened.")  # noqa: T201
    return 0


def _resolved_context() -> str:
    """The resolved context profile as text, or the concrete refusal reason.

    Called at startup so the program always knows its context and never
    quietly defaults to the hub: an unverifiable context is reported as such
    (a concrete diagnostic), and a verified context names the profile. The
    read/trace views still degrade gracefully through their store fallback, but
    the hub's authority is never assumed.
    """
    try:
        profile = resolve_profile()
    except ProfileError as error:
        return f"unverifiable: {error}"
    return f"{profile}"


def _durable_store(*, read_only: bool = False) -> PostgresStore | None:
    """A PostgresStore on the durable log; None when it is unreachable.

    The service's own door, for its follow lookback; commands open the store
    through :mod:`dev_org.entries.cli.durable_store` (issue #4060).

    ``read_only`` constructs a store that performs no DDL, so the read path
    never creates tables or recreates the append-only trigger — reads do not
    mutate the schema (issue #169). A write path keeps the default and owns
    schema initialization on its fresh connection.

    Direct durable-store reach is hub-only (issue #211, specification 7.1):
    without believable hub credentials (an explicit store DSN plus a control
    credential) this helper refuses — it returns None and never opens a
    database connection — so a node or session context cannot reach the store
    at all and must go through the control-plane API instead.
    """
    # A connection the server closed is reopened at the next look (issue #4119).
    return open_hub_store(read_only=read_only, reconnect=True)


def _follow_lookback(*, task: str | None, since: str | None, until: str | None) -> int:
    """Show one delivery's (or a time window's) distinct steps from the durable log (#199).

    An unreachable log is the error of CLI-R18 with exit code 3, never an empty look.
    """
    try:
        return _follow_watch.follow_lookback(
            _durable_store(read_only=True), task=task, since=since, until=until
        )
    except _follow_watch.LookbackLogUnreadableError:
        raise cli_errors.log_unreadable() from None


__all__ = [
    "DEVORG_TMUX_SERVER",
    "BoardIssue",
    "BoardKeeper",
    "CheckoutStatus",
    "DeliveryError",
    "DeliveryRefusedError",
    "EntryRecords",
    "EntryService",
    "InMemoryStore",
    "IssueFacts",
    "KnowledgeProposal",
    "MessageChannel",
    "PostgresStore",
    "RawTraceTail",
    "ScopeRefusedError",
    "SessionComms",
    "SessionRegistry",
    "TmuxSessions",
    "UnknownRoleError",
    "WorkView",
    "board_stamp",
    "durable_events",
    "eligible",
    "hub_credentialed",
    "iter_trace",
    "load_trace",
    "psycopg",
    "read_trace_records",
    "records_of",
    "start_loop",
    "stop_loop",
]
