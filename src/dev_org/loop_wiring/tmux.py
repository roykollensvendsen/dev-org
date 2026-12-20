"""The loop's tmux tick and window commands (TMUX-R1..R32, issue #2035).

This module draws and keeps up dev-org's tmux windows: the one ``devorg``
session's frame, a delivery's window, the ``devorg-<task>`` sessions, and the
pane commands they run. It decides nothing about an attempt. It never imports
the service; the service and the commands import what they call from here.
The trace file is asked of the sinks at call time, so a test that moves the
config folder moves it for these helpers too.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.tmux_sessions import DEVORG_TMUX_SERVER, TmuxSessions
from dev_org.sinks import records as _sinks
from dev_org.sinks.records import log_store

if TYPE_CHECKING:
    from collections.abc import Callable


def _apply_tmux_view(
    *, rows: list[dict[str, object]] | None = None, start: dict[str, object] | None = None
) -> list[str]:
    """Create, update, and repair devorg- sessions from the current work view.

    One reconciler drives both the explicit ``tmux --apply`` and the automatic
    attach at delivery start: it reads the work view of the trace, records a
    delivery's start as a seeded session when one is supplied, and reconciles
    every active row into a ``devorg-<task>`` session (issue #183). When a
    delivery is starting (``start`` is set) the single ``devorg`` session's
    frame and the starting issue's delivery window are also created (TMUX-R1,
    TMUX-R2). Best-effort and silent on no work: a failure to reconcile (no
    trace, no tmux, no rows) never stops a delivery. Returns the names that
    were reconciled.

    TMUX-R32 — this is the *automatic* path (a delivery starting, ``dev-org
    start``): it lays out nothing until the operator has asked. It is gated on
    ``operator_asked()``, the one ``devorg`` session being open and dev-org's
    own; ``dev-org attach`` and ``dev-org tmux --apply`` are the explicit ask
    commands and are not gated here. Once the operator asks, deliveries get
    their windows as before, and once the ``devorg`` session is closed the
    gate closes again.
    """
    sessions: list[str] = []
    try:
        if not TmuxSessions().operator_asked():
            return sessions
        names, diagnostics = _reconcile_tmux(rows or [], start=start)
        diagnostics.extend(_ensure_tmux_frame(start))
    except OSError:
        return sessions
    for diagnostic in diagnostics:
        print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201
    return names


def _ensure_tmux_frame(start: dict[str, object] | None) -> list[str]:
    """Lay the one ``devorg`` session's frame and the starting issue's window.

    ``TMUX-R1`` — the single ``devorg`` session (window 0 ``status``, window 1
    ``loop``) is created by ``dev-org start``/``deliver``. ``TMUX-R2`` — the
    delivery window for the issue being started is created when it is not
    there already. ``TMUX-R13`` — window 0 runs the overview and window 1
    runs ``dev-org log --follow``. Best-effort: a tmux problem is a
    diagnostic, never an error that stops the delivery (TMUX-R30). Returns
    diagnostics.
    """
    if start is None:
        return []
    service = TmuxSessions(
        window_commands={
            "status": _overview_view_command(),
            "loop": _log_window_command(),
        },
        server=DEVORG_TMUX_SERVER,
    )
    diagnostics = service.ensure_devorg_frame()
    external = _text(start, "external_id", "")
    number = "".join(char for char in external if char.isdigit())
    if number:
        issue = int(number)
        _window_id, issue_diagnostics = service.ensure_issue_window(issue)
        diagnostics.extend(issue_diagnostics)
    return diagnostics


def _reconcile_tmux(
    rows: list[dict[str, object]], *, start: dict[str, object] | None = None
) -> tuple[list[str], list[str]]:
    """Reconcile the work-view rows into devorg- sessions; return (names, diag).

    When ``start`` (the starting delivery's context) is given, its task is
    guaranteed a row even on a cold start with an empty trace, so a fresh
    tmux socket still gets its ``devorg-<task>`` session. Rows without an
    explicit model are enriched from the recorded session starts. The one
    service instance is used here and nowhere you can see the work — a single
    reconciler, driven by the recorded session start, not pre-existing trace
    rows alone.
    """
    rows = _rows_with_start(rows, start)
    rows = _enrich_rows_with_models(rows)
    view = _tmux_view_command
    history = "while true; do clear; dev-org session --task {task_id} 2>/dev/null; sleep 5; done"
    service = TmuxSessions(view_command=view, history_command=history, server=DEVORG_TMUX_SERVER)
    names, diagnostics = service.apply(rows)
    # Sessions whose deliveries ended must not linger and look "in flight"
    # (issue #216): remove every dev-org-owned session that is not an active
    # row. Remove only by the ownership marker, never by name prefix
    # (t-GH-688): an operator session that merely starts with ``devorg-`` is
    # never matched. Only do this when we actually know the active set: with
    # no rows at all (an empty trace — e.g. an operator cleared it, or check
    # reset it) the list is "unknown", not "empty", and killing everything
    # would drop an active delivery's session (observed live on #217). So the
    # guard is `rows` truthy, not the reconciled names.
    if rows:
        stale = service.remove_stale(names)
        for name in stale:
            if name == "__server_exited__":
                diagnostics.append(
                    "the dev-org tmux server exited after the removal pass; "
                    "it will be recreated on the next attach (t-GH-688)"
                )
                continue
            diagnostics.append(f"{name}: delivery ended; session removed")
    return names, diagnostics


def _tmux_server_up() -> bool:
    """Whether a tmux server is up, without ever starting one (TMUX-R23).

    tmux starts a server for almost any command it is given, so the loop's
    reconcile must not call tmux when none is running. ``TMUX`` in the
    environment means this very process runs inside one; otherwise the default
    socket file at least exists. This never runs ``tmux`` itself, so it cannot
    start a server by accident.
    """
    if os.environ.get("TMUX"):
        return True
    tmp = os.environ.get("TMUX_TMPDIR") or os.environ.get("TMPDIR") or "/tmp"  # noqa: S108 - tmux's socket dir
    try:
        # tmux's default socket in a socket dir is the file named `default`;
        # a `-L`/`-S` name is started only by a command allowed to. With no
        # `default` socket there is no server, and scanning never starts one.
        return any(entry.name == "default" for entry in os.scandir(tmp))
    except OSError:
        return False


def _tmux_tick() -> None:
    """Put the one ``devorg`` session in order while the loop runs (TMUX-R23).

    Reads the follow trace, decides which issues should have a delivery window
    (from their first ``delivery.started`` up to their ``cleanup.done``), and
    reconciles the one ``devorg`` session — opening what is missing and
    closing windows whose deliveries were cleaned up. It never starts a tmux
    server itself (TMUX-R1, TMUX-R23): when none is up it leaves the session
    alone, and a tmux refusal is a diagnostic, never an error.

    TMUX-R32 — the loop lays out tmux only when the operator has asked. It
    therefore also does nothing while the one ``devorg`` session is not open
    and dev-org's own (``operator_asked()`` is False): the session the loop
    would keep in order comes into existence only via ``dev-org attach`` or
    ``dev-org tmux --apply``. Once the operator closes that session, the tick
    lays out nothing again.
    """
    if not _tmux_server_up():
        return
    service_bound = TmuxSessions(
        window_commands={
            "status": _overview_view_command(),
            "loop": _log_window_command(),
        }
    )
    if not service_bound.operator_asked():
        return
    issues = _tmux_tick_issues()
    _windows, diagnostics = service_bound.reconcile(issues)
    for diagnostic in diagnostics:
        print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201
    del _windows


def _tmux_tick_issues() -> list[int]:
    """The issues that should carry a ``devorg`` delivery window right now.

    Each issue keeps a window from its first ``delivery.started`` until its
    ``cleanup.done`` (TMUX-R3, TMUX-R22), whatever else happened to it; a
    window the operator closed comes back only because the issue is still in
    this list (its state changed), never without a reason.
    """
    store = log_store()
    try:
        records = store.read_all()
    except OSError, ValueError, RuntimeError:
        return []
    started: set[int] = set()
    cleaned: set[int] = set()
    for record in records:
        issue = record.issue
        if issue is None:
            continue
        if record.event_type == "delivery.started":
            started.add(issue)
        elif record.event_type == "cleanup.done":
            cleaned.add(issue)
    return sorted(issue for issue in started if issue not in cleaned)


def _text(start: dict[str, object], key: str, default: str) -> str:
    """The start's ``key`` as text, or ``default`` when it is missing or empty."""
    return str(start.get(key) or default)


def _rows_with_start(
    rows: list[dict[str, object]], start: dict[str, object] | None
) -> list[dict[str, object]]:
    """Guarantee the starting delivery has a row, synthesising one if needed.

    On a cold start the trace has no work-view rows yet, but a delivery is
    genuinely starting. ``start`` carries its own identity and engine/model so
    the pane has content to seed even before the trace records a progress
    event; this is the recorded session start that drives reconciliation.
    """
    if start is None:
        return rows
    task_id = str(start["task_id"])
    for row in rows:
        if row["task_id"] == task_id:
            merged = dict(row)
            merged.setdefault("model", _text(start, "model", "unknown"))
            merged.setdefault("attempt_id", _text(start, "attempt_id", f"a-{task_id}"))
            return [merged, *[r for r in rows if r["task_id"] != task_id]]
    seeded = {
        "task_id": task_id,
        "external_id": _text(start, "external_id", ""),
        "title": _text(start, "title", task_id),
        "priority": "P2",
        "status": _text(start, "status", "running"),
        "engine": _text(start, "engine", "acp"),
        "model": _text(start, "model", "unknown"),
        "attempt_id": _text(start, "attempt_id", f"a-{task_id}"),
        "last_verified_progress": "starting session",
        "stale": False,
    }
    return [seeded, *rows]


def _session_start_models() -> dict[str, object]:
    """The engine model each recorded delivery start carried, by task id."""
    trace = _sinks.trace_path()
    models: dict[str, object] = {}
    try:
        lines = trace.read_text(encoding="utf-8").splitlines()
    except OSError:
        return models
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("event_type") != "session.started":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or not payload.get("model"):
            continue
        task_id = str(record.get("task_id") or "")
        if task_id:
            models[task_id] = payload["model"]
    return models


def _enrich_rows_with_models(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Add the engine model to each row from its recorded session start.

    The model is not part of a work-view row; it lives in the record made when
    the delivery started (issue #183). Reading those records back gives an
    explicit ``tmux --apply`` the same model the automatic attach had, so a
    reattach later shows the same pane content.
    """
    if not rows:
        return rows
    models = _session_start_models()
    if not models:
        return rows
    enriched: list[dict[str, object]] = []
    for row in rows:
        updated = dict(row)
        task_id = str(row["task_id"])
        if not updated.get("model") and task_id in models:
            updated["model"] = models[task_id]
        enriched.append(updated)
    return enriched


def _tmux_view_command(row: dict[str, object]) -> str:
    """The pane command for one row: seed the delivery, then live-follow.

    The first lines name the issue, attempt, engine/model, latest observed
    action, and latest independently verified result, so even a cold-started
    pane shows why it exists; the banner is part of the follow loop, so it is
    re-drawn with every refresh instead of being cleared away.
    """
    task_id = str(row["task_id"])
    issue = str(row.get("external_id") or task_id)
    attempt = str(row.get("attempt_id") or f"a-{task_id}")
    engine = str(row.get("engine") or "acp")
    # Never a silent "default": a delivery whose model is not recorded is shown
    # honestly as unknown (t-GH-233), so a reattach after the trace is cleared
    # cannot masquerade a missing value as the engine's real choice.
    model = str(row.get("model") or "unknown")
    action = str(row.get("last_verified_progress") or "starting session")
    verified = str(row.get("last_verified_progress") or str(row.get("verified_result") or "none yet"))
    lines = [
        f"DEV-ORG {task_id}",
        f"issue:    {issue}",
        f"attempt:  {attempt}",
        f"engine:   {engine}",
        f"model:    {model}",
        f"action:   {action}",
        f"verified: {verified}",
    ]
    banner = " ".join(f"echo {shlex.quote(line)};" for line in lines)
    # The pane runs one dev-org process: it prints the banner once, then
    # ``exec``s the live follow loop so follow becomes the pane's own process
    # and has its own cursor (--cursor devorg-<task>, never the operator's
    # stream, #302). When the delivery's follow exits (its delivery has
    # ended), ``exec`` means the shell is gone with it, so the pane stops
    # refreshing instead of being restarted around a ``while true`` (t-GH-769).
    loop = f"{banner} echo; exec dev-org follow --watch 5 --cursor devorg-{task_id} 2>/dev/null"
    return f"sh -c {shlex.quote(loop)}"


def _log_window_command() -> str:
    """Window 1's pane command: the whole log, following (TMUX-R13, LOG-R19).

    ``dev-org log --follow`` is the one window that scrolls. It owns its own
    lines and its live line (the log page, LOG-R19); closing it stops
    nothing, because the loop does not run in it (OD-TMUX-5).
    """
    return "dev-org log --follow"


def _transcript_command(issue: int) -> str:
    """A delivery window's transcript pane: the session, redrawn in place.

    The right pane of a delivery window at 120 columns or more shows what the
    engine told it (TMUX-E8): ``dev-org session --task t-GH-<issue>``, drawn
    again every 5 seconds so the transcript stays current. The window names
    the issue by number, and its task is ``t-GH-<issue>`` by the loop's own
    naming (the drill-in task id, as ``_issue_number`` reads it back).
    """
    loop = f"while true; do clear; dev-org session --task t-GH-{issue} 2>/dev/null; sleep 5; done"
    return f"sh -c {shlex.quote(loop)}"


def _overview_view_command() -> str:
    """Window 0's pane command: the overview, redrawn in place every 5 seconds.

    The pane shows what ``dev-org status`` prints at its own width, with
    seconds in the read time, and shrinks TODAY, NEXT, CHECKING and RUNNING
    to their heading until the pane holds them (TMUX-E4, TMUX-R13).
    ``dev-org status --watch`` is one process: it reads the trace only from
    where it stopped, redraws the overview in place on its own cadence, and
    never starts a fresh ``dev-org status`` (and a whole trace read) each
    round (t-GH-769). A view that cannot be read draws nothing; the pane keeps
    its last drawing until the next drawing succeeds.
    """
    return "dev-org status --watch"


def _record_session_start(
    start: dict[str, object],
    durable: Callable[[dict[str, object]], None] | None = None,
) -> None:
    """Record a delivery start so reconciliation and the durable log can see it.

    The delivery's own context (issue, attempt, engine, model) is written as a
    ``session.started`` event line before the engine begins. It feeds both the
    recovery trace and the durable store (the authoritative event sink), so a
    fresh ``follow`` reads it from the durable without a ``reconstruct`` and a
    later explicit ``tmux --apply`` still seeds a pane even from an otherwise
    empty store (t-GH-619). ``durable`` is an optional already-built durable
    appender shared with the engine and the delivery sink; when omitted the
    start builds its own best-effort one. Best-effort: a write failure never
    stops the delivery.
    """
    trace = _sinks.trace_path()
    durable = _sinks.durable_event_sink() if durable is None else durable
    node_id = _text(start, "node", "")
    record: dict[str, object] = {
        "event_type": "session.started",
        "task_id": str(start["task_id"]),
        "title": _text(start, "title", str(start["task_id"])),
        "organization_id": "o-1",
        "project_id": "p-1",
        "source": _text(start, "engine", "acp"),
        # The attempt's own run identity at the top of the record too, so the
        # trace loaders and reconstruction can attribute this start to its
        # run rather than the whole task (issue #193).
        "attempt_id": _text(start, "attempt_id", "a-" + str(start["task_id"])),
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "session_started": True,
            "agent_reported": True,
            # A model nobody recorded is unknown, never a word like "default"
            # that reads as a real choice (LOG-R6, DEL-R41).
            "model": _text(start, "model", "unknown"),
            "attempt_id": _text(start, "attempt_id", "a-" + str(start["task_id"])),
            **({"node": node_id} if node_id else {}),
        },
    }
    try:
        trace.parent.mkdir(parents=True, exist_ok=True)
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        return
    if durable is not None:
        try:
            durable(record)
        except Exception:  # noqa: BLE001 - a durable-log write never stops the delivery
            return
