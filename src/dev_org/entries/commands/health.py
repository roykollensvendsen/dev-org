"""The ``health`` command: one screen answers the operator's watch agenda (CLI-R24).

The 2-hourly watch used to grep raw ``follow.jsonl`` with python one-liners
to answer five questions. ``dev-org health`` answers all five on one screen,
read-only, in the visual language the other views share (CLI-R14-CLI-R20):

1. **sessions** — which `t-GH-*` is live and which is a stale view, with a
   stale view that still has a live delivery process named as such.
2. **next** — what the loop would pick, and the precise why (holding pull
   request, branch, dependency) when it cannot.
3. **holds** — files held by open pull requests or branches with no live
   process, the hanging-claim inventory.
4. **chain** — the highest-priority dependency chain: which links are open,
   which is next, and whether the chain is moving or blocked and by whom.
5. **last** — the newest and the oldest real event across the sessions,
   their ages from the durable log, consolidated on one line.

The whole report fits one screen of 80 by 24 (CLI-R48): a longer one is cut
at a whole row and ends with a line that counts the rows left out.

Alongside the five, and read from the watch's own heartbeat file, the screen
answers *when the watch's merge pass last ran* and whether it is silent past
the bound (a silent pass is a fault the watch restarts on, issue #580) — the
operator's "when did the merge pass last run?" from one command or one file.

Green = working as intended; amber = attention (a stale view, a waiting
pick, a chain held); red = broken (a blocked loop, a failed session, a
chain or hand that cannot move). Colour and the unicode marks appear only
on a terminal without ``NO_COLOR``; through a pipe the same view uses the
ASCII marks and no escape codes (CLI-R15, CLI-R5).

The facts come from the board, the durable log and the process table through
the seams below, so the view reads them the same way in production and in a
test; the words come from :mod:`dev_org.entries.cli.cli_view`, the vocabulary every view
shares. The live-vs-stale decision reuses the delivery process tags the night
blockage script searches for, so the two agree on what "live" means.

This module is the command's entry and keeps its old import path for its
callers; what it reads lives in :mod:`dev_org.entries.commands.status.health_gather`
and how it draws in :mod:`dev_org.entries.commands.status.health_render`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from dev_org.core.board.loop.board_loop.out_of_credit import CREDIT_BACK, OUT_OF_CREDIT, credit_lines
from dev_org.core.merge.main_watch.leak_lesson import health_line, read_kept
from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands.status.backup_line import BACKED_UP, MISSED, backup_lines
from dev_org.entries.commands.status.health_fit import fit_screen
from dev_org.entries.commands.status.health_gather import (
    REPO,
    ChainStatus,
    HoldingClaim,
    MergePass,
    NextPick,
    Refusal,
    SessionRow,
    _blocked,
    _board,
    _live_issues,
    _loop_running,
    _merge_pass_heartbeat,
    _now,
    _session_rows,
    _trace_rows,
    chain_status,
    holding_claims,
    last_refusal,
    next_pick,
)
from dev_org.entries.commands.status.health_render import HealthFacts, _Style
from dev_org.entries.commands.status.health_render import render as _render
from dev_org.foundation.state import forms
from dev_org.model.results.model_failures import model_call_lines
from dev_org.service import settings
from dev_org.service.loop import service

#: The trace's event types the health screen reads: refusals, credit, backups and model calls (issue #6718).
_HEALTH_KINDS = frozenset(
    {"loop.failed", OUT_OF_CREDIT, CREDIT_BACK, BACKED_UP, MISSED, "session.engine_error", "session.usage"}
)

if TYPE_CHECKING:
    import argparse


def health(args: argparse.Namespace) -> int:
    """One screen answers the operator's watch agenda: sessions, next, holds, chain, last.

    ``dev-org health`` reads the board, the durable log and the process table
    read-only and prints a single screen: which delivery sessions are live and
    which are stale views, what the loop would pick next and why, which open
    claims hang with no live process, the state of the priority-1 dependency
    chain, and the consolidated last real event per session. Green is working,
    amber is attention, red is broken; colour and the unicode marks appear only
    on a terminal without ``NO_COLOR``, and a pipe gets the ASCII marks and no
    escape codes. It changes nothing.
    """
    del args
    now = _now()
    try:
        issues = _board(REPO)
        board_ok = True
    except Exception:  # noqa: BLE001 - a lost board is one answer: the report names it
        issues, board_ok = [], False
    rows = _trace_rows()
    live = _live_issues()
    loop_running = _loop_running()
    blocked = _blocked()
    style = _Style(
        width=cli_view.view_width(),
        ascii_marks=cli_view.ascii_marks(),
        colour=cli_view.colour_allowed(),
    )
    sessions = _session_rows(rows, issues, live, now=now)
    merge = _merge_pass_heartbeat(now=now)
    # The newest refused delivery (t-GH-615) and last night's failed and
    # retried model calls per model (t-GH-835), read from the same trace.
    records = service.records_of(settings.CONFIG_DIR / "follow.jsonl", _HEALTH_KINDS)
    refusal = last_refusal(records, now=now)
    report = _render(
        HealthFacts(
            sessions=sessions,
            issues=issues,
            live=live,
            loop_running=loop_running,
            board_ok=board_ok,
            blocked=blocked,
            repo=REPO,
            now=now,
            style=style,
            merge=merge,
            refusal=refusal,
        )
    )
    # An engine out of credit is named in the first round (issue #5262).
    extra = [
        *credit_lines(records),
        *backup_lines(records, now=now),
        health_line(read_kept(forms.leak_count_path())),
        *model_call_lines(records, now=now),
    ]
    # The whole report fits one screen of 80 by 24 (CLI-R48).
    for line in fit_screen([*report, *extra]):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def render(**facts: object) -> list[str]:
    """The one-screen report, drawn from the health facts it holds.

    The command builds one :class:`HealthFacts` record and draws from it; a
    caller that still holds the facts one by one passes them by name and the
    record is built here, so the old callers' lines are unchanged.
    """
    return _render(HealthFacts(**cast("dict[str, Any]", facts)))


__all__ = [
    "ChainStatus",
    "HoldingClaim",
    "MergePass",
    "NextPick",
    "Refusal",
    "SessionRow",
    "chain_status",
    "health",
    "holding_claims",
    "last_refusal",
    "next_pick",
    "render",
]
