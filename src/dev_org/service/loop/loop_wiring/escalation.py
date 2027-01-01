"""The loop's escalation glue: store, policy, probe and step (DEL-R59, issue #1963).

The escalation rules stay in ``core/escalation.py``; this module wires them to
dev-org's own log, the health facts and the operator's settings. It never
imports the service: the one service helper it needs, the merge pass's snapshot
reader, is handed in by the caller. Its names are public, so callers and tests
reach them without a private-access exception (issue #1998).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.delivery.attempts.escalation import (
    REPEAT_WINDOW_S,
    EscalationPolicy,
    EscalationProbe,
    EscalationState,
    Escalator,
    loop_down_case,
    no_merge_case,
    repeated_failure_case,
    standing_alarm_case,
)
from dev_org.foundation.state.trace_file import append_record
from dev_org.foundation.state.trace_records.trace_window import read_trace_since
from dev_org.foundation.support import hub_repo
from dev_org.service import settings
from dev_org.service.journal.sinks import records as _sinks

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    #: Reads the open pull requests, shaped with the merge gates' facts.
    MergeSnapshots = Callable[[GitHubAdapter], list[dict[str, object]]]


def escalation_state_path() -> pathlib.Path:
    """The durable escalation-state file, moved like the merge state by CONFIG_DIR."""
    return settings.CONFIG_DIR / "escalation-state.json"


class EscalationJsonStore:
    """A durable JSON store for the escalation state (one session at a time).

    Mirrors ``MergeStateStore``: a missing file is the safe default, a corrupt
    or unreadable file fails closed (no active session, no spend from today is
    known), so a broken store cannot start or refund a session.
    """

    def __init__(self, path: pathlib.Path | None = None) -> None:
        """Keep the state at ``path``, or at the configured file by default."""
        self.path = path or escalation_state_path()

    def load(self) -> EscalationState:
        """Today's state, or the default when the file is missing or corrupt."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return EscalationState()
        except OSError:
            return EscalationState()
        try:
            data = json.loads(text)
        except ValueError:
            return EscalationState()
        return EscalationState.from_dict(data)

    def save(self, state: EscalationState) -> None:
        """Write the state atomically, as the merge store does."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(state.to_dict()) + "\n", encoding="utf-8")
        temporary.replace(self.path)


def escalation_policy() -> EscalationPolicy:
    """The DEL-R59 bounds: a time budget and a daily cap.

    The operator can tune them through ``DEVORG_ESCALATION_*`` variables the
    same way the other rig settings are tuned; the defaults are the standing
    DEL-R59 choices: a bounded session and a small daily spend on the owner's
    subscription.
    """
    return EscalationPolicy(
        session_time_s=env_int("DEVORG_ESCALATION_TIME_S", 45 * 60),
        sessions_per_day=env_int("DEVORG_ESCALATION_PER_DAY", 2),
    )


def env_int(name: str, default: int) -> int:
    """One bound the operator set, or the default when unset or unreadable."""
    raw = os.environ.get(name, "")
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(1, value)


def escalation_start_session(mandate: str) -> object:
    """Open one stuck-repair session on the owner's Claude subscription.

    This is the composition seam DEL-R59 names: the escalation policy decided
    a session may start, and this callable opens it with the mandate the core
    built. In this delivery it journals the start on the trace (so the stuck
    repair is observable even before a live session is wired); a later
    delivery drives the Claude Code adapter with the mandate in dev-org's own
    working copy. Best-effort: a journal failure never fails the loop.
    """
    record: dict[str, object] = {
        "event_type": "escalation.started",
        "task_id": "",
        "title": "stuck-repair",
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"mandate": mandate},
    }
    try:
        append_record(settings.CONFIG_DIR / "follow.jsonl", record)
    except OSError:
        return None
    return None


def loop_escalate(repo: str, merge_snapshots: MergeSnapshots) -> Callable[[], str]:
    """The loop's own stuck-detection step (DEL-R59, t-GH-729).

    Each cycle this reads dev-org's own log and the health facts and lets the
    escalation policy decide whether a stuck-repair session may start now.
    One session runs at a time, within a daily cap and a time budget; a spent
    subscription budget is reported, not retried. What the session needs from
    a person reaches the operator as one notice naming the action. The step
    is best-effort and anonymous to the loop (ADR-DEV-012): a fact that
    cannot be read means that case is not stuck, so the loop never stops.
    ``merge_snapshots`` is the caller's reader of the open pull requests.
    """
    del repo  # the trace and the config drive the read, not the repository's name

    def _step() -> str:
        probe = escalation_probe(merge_snapshots)
        store = EscalationJsonStore()
        budget = settings.claude_code_budget()
        escalator = Escalator(
            start=escalation_start_session,
            store=store,
            policy=escalation_policy(),
            usage_ok=lambda: budget is None or budget > 0,
            now=lambda: datetime.now(UTC),
        )
        return escalator.decide(probe).outcome

    return _step


def escalation_probe(merge_snapshots: MergeSnapshots) -> EscalationProbe:
    """The caller's answer to "is dev-org stuck now?", from dev-org's own log.

    Reads the trace and the health facts and picks the highest-priority
    DEL-R59 case that holds (no merge, a repeated failure, the loop down, a
    standing alarm). A fact that cannot be read means that case is not stuck,
    so the loop never acts on a guess.
    """
    now = datetime.now(UTC)
    merge_bound_s = env_int("DEVORG_ESCALATION_MERGE_SILENT_S", 3 * 60 * 60)
    # Only the hours the cases look at, read from the end: the whole trace passes 600 MB (issue #6664).
    since = now - timedelta(seconds=max(REPEAT_WINDOW_S, merge_bound_s))
    records = read_trace_since(settings.CONFIG_DIR / "follow.jsonl", since)
    case = repeated_failure_case(records, now=now, attempts=3)
    if case is not None:
        log_lines = recent_log_lines(records, limit=8)
        return EscalationProbe(case=case, log_lines=log_lines)
    case = no_merge_case(
        records,
        now=now,
        bound_s=merge_bound_s,
        has_mergeable_work=escalation_has_mergeable(merge_snapshots),
    )
    if case is not None:
        log_lines = recent_log_lines(records, limit=8)
        return EscalationProbe(case=case, log_lines=log_lines)
    case = loop_down_case(
        loop_is_running=escalation_loop_running(),
        restart_was_tried=escalation_restart_tried(records, now),
    )
    if case is not None:
        log_lines = recent_log_lines(records, limit=8)
        return EscalationProbe(case=case, log_lines=log_lines)
    case = standing_alarm_case(
        alarm_standing_s=escalation_alarm_age(),
        bound_s=env_int("DEVORG_ESCALATION_ALARM_S", 6 * 60 * 60),
    )
    if case is not None:
        log_lines = recent_log_lines(records, limit=8)
        return EscalationProbe(case=case, log_lines=log_lines)
    return EscalationProbe(case=None)


def recent_log_lines(records: list[dict[str, object]], *, limit: int) -> tuple[str, ...]:
    """The newest ``limit`` trace lines, oldest first, for the mandate's evidence."""
    rows: list[str] = []
    for record in records:
        if not isinstance(record.get("event_type"), str):
            continue
        rows.append(f"{record.get('occurred_at', '')} {record.get('event_type')} {record.get('task_id', '')}")
    return tuple(rows[-limit:])


def escalation_has_mergeable(merge_snapshots: MergeSnapshots) -> bool:
    """Whether an open, mergeable pull request is waiting.

    Reads the open pull requests through the same GitHub App the merge pass
    uses; when the credential or the board is absent, it is ``False`` so the
    no-merge case is not raised on a guess. Best-effort, like every loop step.
    """
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        return False
    try:
        repo = hub_repo.hub_repository()
        adapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)
        snapshots = merge_snapshots(adapter)
    except Exception:  # noqa: BLE001 - an unreadable board means no mergeable-now verdict
        return False
    return any(not bool(s.get("draft")) for s in snapshots)


def escalation_loop_running() -> bool:
    """Whether a ``work --loop`` process is alive.

    Mirrors the health view's own read; an unreadable process table means
    ``False`` (conservative), but the loop-down case also needs a restart that
    was tried, so a plain read failure alone does not raise it.
    """
    ps = shutil.which("ps")
    if ps is None:
        return False
    try:
        probe = subprocess.run(  # noqa: S603 - ps with our own literal arguments
            [ps, "-eo", "args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError, subprocess.TimeoutExpired:
        return False
    return any("dev-org work --loop" in line for line in probe.stdout.splitlines())


def escalation_restart_tried(records: list[dict[str, object]], now: datetime) -> bool:
    """Whether dev-org itself tried a restart recently, from its own log.

    A restart event inside the recent window is that trial; without one the
    loop-down case stays quiet, because DEL-R59 only acts after a restart
    alone was tried.
    """
    bound = 60 * 60
    for record in records:
        if not isinstance(record, dict):
            continue
        if str(record.get("event_type") or "").startswith("loop.restart"):
            at = _sinks.record_moment(record.get("occurred_at"))
            if at is not None and (now - at).total_seconds() <= bound:
                return True
    return False


def escalation_alarm_age() -> float | None:
    """How long the same alarm has stood in the health view, or None.

    Reads the blockage notice file's age when it exists; a blockage is the
    clearest standing alarm. The health view's other alarms (LOOP DOWN,
    MERGE SILENT) are covered by the loop-down and no-merge cases, so this
    helper reads the ``BLOCKED`` notice as the standing-alarm representative.
    """
    blocked = settings.CONFIG_DIR / "BLOCKED.md"
    if not blocked.exists():
        return None
    try:
        age = datetime.now(UTC).timestamp() - blocked.stat().st_mtime
    except OSError:
        return None
    return max(age, 0.0)
