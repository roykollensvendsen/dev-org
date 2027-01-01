"""One picking loop at a time: the picking lease and the loops register (t-GH-1200).

A graceful restart used to leave the old loop picking beside the new one, so
two loops each owned a "lane a" and moved each other's workspaces. This module
keeps the rule that at most one loop picks new work:

- ``loops/picker.json`` in the state folder is the picking lease. It names the
  one loop (pid and start marker) that may pick. A new loop claims it only when
  no live loop holds it.
- ``loops/<pid>.json`` registers every loop process with its start time and
  role, ``picking`` or ``draining``, so ``dev-org status`` can list them.
- A loop asked to stop, or whose lease another loop now holds, turns to
  ``draining``: it gives the lease up, picks nothing more, finishes or hands
  over its live sessions and exits, recording ``loop.drained`` with its pid.

The module knows only files and processes, never an engine or adapter
(ADR-DEV-012); liveness reuses the loop lock's start-marker check (DEL-R28).
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop import loop_lock
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

PICKING = "picking"
DRAINING = "draining"

#: The event a replaced loop writes when it exits.
DRAINED_EVENT = "loop.drained"

#: The record field a loop sets once its start guard has passed (issue #5505).
GUARD_PASSED = "guard_passed"

#: The source name the loop's events carry in the trace.
LOOP_SOURCE = "dev-org-loop"

#: How much of the trace's end is read for the loop's last event. The loop
#: writes several each minute, and a day's trace passes 400 MB.
TRACE_TAIL_BYTES = 4_000_000


@dataclass(frozen=True)
class LoopProcess:
    """One registered loop process: its pid, age in seconds and role."""

    pid: int
    age_s: int
    role: str


@dataclass(frozen=True)
class DeadPicker:
    """A loop that died while it held the picking lease."""

    #: When it last wrote an event, or None when no such event can be read.
    last_event_at: datetime | None


def _folder(root: Path | None) -> Path:
    return (Path(root) if root is not None else forms.state_dir()) / "loops"


def _read(path: Path) -> dict[str, object] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return raw if isinstance(raw, dict) else None


def _write(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    tmp.replace(path)


def _alive(raw: dict[str, object]) -> bool:
    """Whether the process a record names still runs (same pid and start marker)."""
    try:
        pid = int(str(raw["pid"]))
    except KeyError, ValueError:
        return False
    ticks = raw.get("start_ticks")
    record = loop_lock.LoopLock(
        version="",
        pid=pid,
        started_at=datetime.now(UTC),
        start_ticks=int(str(ticks)) if ticks is not None else None,
    )
    return loop_lock.is_live(record)


def _record(pid: int, role: str, started_at: str) -> dict[str, object]:
    return {"pid": pid, "start_ticks": loop_lock.start_ticks(pid), "role": role, "started_at": started_at}


def holder(root: Path | None = None) -> int | None:
    """The pid of the live loop that holds the picking lease, or None."""
    raw = _read(_folder(root) / "picker.json")
    if raw is None or not _alive(raw):
        return None
    return int(str(raw["pid"]))


def picking_since(root: Path | None = None) -> datetime | None:
    """When the live loop that holds the picking lease took it, or None when none does."""
    raw = _read(_folder(root) / "picker.json")
    if raw is None or not _alive(raw):
        return None
    return _moment(raw.get("started_at"))


def dead_picker(trace: Path, root: Path | None = None) -> DeadPicker | None:
    """The loop that died holding the picking lease, or None when none did.

    A loop that ends in order, or hands over to a new one, gives the lease up
    first, so a lease that names a gone process is left by a loop that died
    (DEL-R17). ``trace`` is where the time of its last event is read.
    """
    raw = _read(_folder(root) / "picker.json")
    if raw is None or "pid" not in raw or _alive(raw):
        return None
    last = _last_loop_event(trace)
    started = _moment(raw.get("started_at"))
    if last is not None and started is not None and last < started:
        last = None  # an earlier loop wrote it; this one died before its first event
    return DeadPicker(last_event_at=last)


def _last_loop_event(trace: Path) -> datetime | None:
    """When a loop last wrote an event of its own, read from the trace's end."""
    try:
        with trace.open("rb") as handle:
            handle.seek(max(0, handle.seek(0, os.SEEK_END) - TRACE_TAIL_BYTES))
            lines = handle.read().splitlines()
    except OSError:
        return None
    moments = (_loop_event_moment(line) for line in reversed(lines))
    return next((moment for moment in moments if moment is not None), None)


def _loop_event_moment(line: bytes) -> datetime | None:
    """The time of one trace line when it is a loop's own event, else None.

    Other commands write under the loop's source name too: ``status`` notes a
    board read from the kept copy. Only the loop's ``loop.`` events count.
    """
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("source") != LOOP_SOURCE:
        return None
    if not str(record.get("event_type")).startswith("loop."):
        return None
    return _moment(record.get("occurred_at"))


def _moment(value: object) -> datetime | None:
    """A recorded ISO 8601 time, in UTC when it names no zone, or None."""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def claim(root: Path | None = None, *, pid: int | None = None) -> int | None:
    """Take the picking lease for this loop; returns the pid that blocks it, or None.

    A live loop that already picks keeps the lease, and the caller must not
    start: that is the guard the watch runs into (AC2).
    """
    own = pid if pid is not None else os.getpid()
    lease = _folder(root) / "picker.json"
    current = holder(root)
    if current is not None and current != own:
        return current
    if current is None:
        # A stale lease names a loop that is gone; clear it, then create the
        # lease exclusively so two loops starting at once cannot both pick.
        with contextlib.suppress(OSError):
            lease.unlink()
    record = _record(own, PICKING, datetime.now(UTC).isoformat())
    lease.parent.mkdir(parents=True, exist_ok=True)
    try:
        with lease.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except FileExistsError:
        winner = holder(root)
        if winner is not None and winner != own:
            return winner
        _write(lease, record)
    _write(_folder(root) / f"{own}.json", record)
    return None


def _set_role(root: Path | None, pid: int, role: str) -> None:
    path = _folder(root) / f"{pid}.json"
    raw = _read(path) or _record(pid, role, datetime.now(UTC).isoformat())
    raw["role"] = role
    _write(path, raw)


def mark_guard_passed(root: Path | None = None, *, pid: int | None = None) -> None:
    """Note in this loop's record that its start guard let it run (issue #5505).

    The night watch leaves the rig's checkout alone until it reads this field,
    so it never moves the files under a loop still checking them. Only an
    existing record is changed: a loop that never registered writes nothing.
    """
    path = _folder(root) / f"{pid if pid is not None else os.getpid()}.json"
    raw = _read(path)
    if raw is None:
        return
    raw[GUARD_PASSED] = True
    _write(path, raw)


def release(root: Path | None = None, *, pid: int | None = None) -> None:
    """Give the lease up and mark this loop draining: it picks nothing more."""
    own = pid if pid is not None else os.getpid()
    lease = _folder(root) / "picker.json"
    raw = _read(lease)
    if raw is not None and str(raw.get("pid")) == str(own):
        with contextlib.suppress(OSError):
            lease.unlink()
    _set_role(root, own, DRAINING)


def guarded_stop(
    stop_requested: Callable[[], str | None],
    root: Path | None = None,
    *,
    pid: int | None = None,
) -> Callable[[], str | None]:
    """Wrap the loop's stop question so a replaced loop stops picking.

    The loop asks this at each cycle boundary. A pending stop (the restart's
    marker) releases the lease at once, so the new loop may claim it while
    this one drains. A lease now held by another loop also stops this one.
    """
    own = pid if pid is not None else os.getpid()

    def ask() -> str | None:
        author = stop_requested()
        current = holder(root)
        if author is None and current is not None and current != own:
            author = f"replaced by loop {current}"
        if author is not None:
            release(root, pid=own)
        return author

    return ask


def drained(root: Path | None = None, *, pid: int | None = None) -> dict[str, object]:
    """Unregister this loop as it exits; returns the ``loop.drained`` payload."""
    own = pid if pid is not None else os.getpid()
    release(root, pid=own)
    with contextlib.suppress(OSError):
        (_folder(root) / f"{own}.json").unlink()
    return {"pid": own}


def loops(root: Path | None = None, *, now: datetime | None = None) -> list[LoopProcess]:
    """Every live registered loop with its pid, age and role, oldest first."""
    moment = now if now is not None else datetime.now(UTC)
    found: list[LoopProcess] = []
    folder = _folder(root)
    for path in sorted(folder.glob("[0-9]*.json")) if folder.is_dir() else []:
        raw = _read(path)
        if raw is None or not _alive(raw):
            with contextlib.suppress(OSError):
                path.unlink()
            continue
        try:
            started = datetime.fromisoformat(str(raw["started_at"]))
        except KeyError, ValueError:
            started = moment
        age = max(0, int((moment - started).total_seconds()))
        found.append(LoopProcess(pid=int(str(raw["pid"])), age_s=age, role=str(raw.get("role", PICKING))))
    return sorted(found, key=lambda loop: -loop.age_s)


def status_lines(root: Path | None = None) -> list[str]:
    """The ``dev-org status`` lines: one per loop process with pid, age and role."""
    return [f"loop pid {loop.pid}: {loop.role}, up {loop.age_s // 60} min" for loop in loops(root)]


__all__ = [
    "DRAINED_EVENT",
    "DRAINING",
    "GUARD_PASSED",
    "PICKING",
    "DeadPicker",
    "LoopProcess",
    "claim",
    "dead_picker",
    "drained",
    "guarded_stop",
    "holder",
    "loops",
    "mark_guard_passed",
    "release",
    "status_lines",
]
