"""The constructed-backlog scenario runner (epic #198, t-GH-444).

A scenario is a module under ``tests/backlog/`` that documents the failure
class it injects in its docstring (acceptance criterion 1), builds a
constructed backlog out of plain issue files on a ``LocalBoard``, and runs
the whole loop through the file-based board adapter
(``board_wiring.fetch_open_issues("local:<dir>")``). The runner collects the
loop's full event trail -- ``loop.picked``, ``loop.skipped`` with reasons and
``loop.delivered`` -- and hands it to the scenario, which asserts what the
loop must have done with the injected fault.

The scenario surfaces here instead of living in the selection's unit tests so
the loop's whole board-facing workflow is exercised end to end with each new
failure class: the board is files, the loop reads it, chooses, delivers and
records, all through the real adapter. Wiring the loop to fetch and to record
is the only thing the runner does; every scenario shares that one seam.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.local import LocalBoard
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: The event types the runner keeps on the trail, in the order shown.
TRAIL_EVENT_TYPES = ("loop.picked", "loop.skipped", "loop.delivered", "loop.no_eligible")

#: The night failure classes this suite guards (t-GH-444), each mapped to the
#: scenario that protects it. The convention: every new failure class the loop
#: meets gets exactly one scenario named here when its delivery lands, so the
#: board-facing workflow is re-tested end to end as the loop changes. A class
#: without a scenario is a regression waiting to happen; the test suite refuses
#: the manifest to grow an unknown class without its scenario.
PROTECTED_CLASSES: dict[str, str] = {
    "stale-checkout picks a non-ready issue": "scenario_1",
    "a torn trace line stops the loop": "scenario_2",
    "a delivery held on an open dependency is silent": "scenario_3",
    "an issue missing only ready is started silently": "scenario_4",
}


class Trail:
    """One loop's full audit event trail, as a scenario asserts on it.

    Keeps every event the loop emitted, plus handy views a scenario uses:
    which issues were picked and delivered, and the reason each skipped issue
    waited. The trail is plain data so a scenario reads it exactly as the loop
    wrote it.
    """

    def __init__(self, events: list[tuple[str, dict[str, object]]]) -> None:
        """Bind the trail to the ordered event list the loop emitted."""
        self.events = events

    def picked(self) -> list[str]:
        """The external ids of the issues the loop chose to start."""
        return [str(payload["external_id"]) for kind, payload in self.events if kind == "loop.picked"]

    def delivered(self) -> list[str]:
        """The external ids of the issues the loop delivered."""
        return [str(payload["external_id"]) for kind, payload in self.events if kind == "loop.delivered"]

    def skipped(self) -> list[tuple[str, str]]:
        """Every skip as ``(external_id, reason)``, in the loop's order."""
        return [
            (str(payload["external_id"]), str(payload.get("reason", "")))
            for kind, payload in self.events
            if kind == "loop.skipped"
        ]

    def no_eligible(self) -> list[str]:
        """The open issues a look reported as having nothing eligible, if any."""
        open_ids: list[str] = []
        for kind, payload in self.events:
            if kind != "loop.no_eligible":
                continue
            open_ids.extend(str(external_id) for external_id in payload.get("open", []))
        return open_ids

    def skip_reason(self, external_id: str) -> str | None:
        """The reason the loop named for one issue's skip, or None when it did not skip."""
        for skipped_id, reason in self.skipped():
            if skipped_id == external_id:
                return reason
        return None


def build_backlog(issues: list[dict[str, object]], board_dir: Path) -> LocalBoard:
    """Write the constructed backlog's issue files onto a fresh local board.

    Each ``issues`` entry is one issue's fields as ``LocalBoard.save_issue``
    takes them (``external_id``, ``title``, ``state``, ``labels``, ``body``).
    A ready delivery issue is one whose body follows the slice grammar and
    whose labels carry ``ready`` plus one ``type:`` and one ``prio:`` label.
    """
    board = LocalBoard(board_dir)
    for fields in issues:
        board.save_issue(str(fields["external_id"]), fields)
    return board


def _recording_sink(trace_path: Path | None) -> Callable[[str, dict[str, object]], None]:
    """An event sink that keeps the trail and appends every event to the trace file.

    Each event lands as one JSONL line, the way the loop's real trace is kept;
    the runner reads well-formed lines back and skips a malformed one exactly
    like the loop's own trace reader does (a torn line must not stop the loop).
    """

    def sink(event_type: str, payload: dict[str, object]) -> None:
        if trace_path is None:
            return
        entry = {"event": event_type, "payload": payload}
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        with trace_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")

    return sink


def read_trace(trace_path: Path) -> list[dict[str, object]]:
    """Every well-formed JSONL record in a trace file, skipping torn lines.

    The recovery trace is JSONL and a crash can leave a torn final line; a
    well-formed reader must skip it, never fail on it (the night that preceded
    a silent loop). This mirrors ``service.read_trace_records`` so the suite
    and the operator's view agree on what a torn line means.
    """
    records: list[dict[str, object]] = []
    try:
        lines = trace_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return records
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def _inside_board_path(board_dir: Path, candidate: Path) -> bool:
    """Whether a journal path lies inside the scenario's own board folder.

    ``resolve`` follows no symlinks the caller made (and a test board is fresh
    under a temporary folder), so an outside path can never alias into the
    board and a board path can never escape it. It returns False for a
    candidate that is not under ``board_dir``.
    """

    def resolved(path: Path) -> Path:
        try:
            return path.resolve()
        except OSError:  # an unresolvable path is not inside the board
            return path

    try:
        resolved(candidate).relative_to(resolved(board_dir))
    except ValueError:
        return False
    return True


def run_loop(
    board_dir: Path,
    *,
    trace_path: Path | None = None,
    check_checkout: Callable[[], object] | None = None,
) -> Trail:
    """Run one pass of the loop over the constructed board and return its trail.

    The loop fetches through ``board_wiring.fetch_open_issues("local:<dir>")`` --
    the real file-based board adapter -- and records every choice and result
    on the trail. Delivery is a double: it reports a made-up PR and does not
    touch an engine, so the scenario asserts the loop's board-facing workflow
    (pick, skip with reason, deliver) without the GEN-R44 seams those slices
    will add. ``check_checkout`` stands in for the refuse-at-start guard where
    a scenario needs the loop not to be refused because this test checkout is
    behind.

    The suite journals each scenario into its own trace copy, never the
    operator's live one (t-GH-617): ``trace_path`` is the JSONL file each event
    is appended to, and it defaults to a ``trace.jsonl`` inside the scenario's
    own board folder. A trace path that lies outside the board folder is
    refused, so a scenario can never be pointed at the operator's
    ``follow.jsonl`` and pollute the live trace or the durable projection.
    """
    if trace_path is not None:
        if not _inside_board_path(board_dir, trace_path):
            message = (
                "the suite journals each scenario into its own board folder; "
                f"{trace_path} lies outside {board_dir}"
            )
            raise ValueError(message)
    else:
        trace_path = board_dir / "trace.jsonl"

    def deliver(chosen: object) -> str:
        return f"PR-{getattr(chosen, 'external_id', chosen)!s}"

    events: list[tuple[str, dict[str, object]]] = []

    def on_event(event_type: str, payload: dict[str, object]) -> None:
        events.append((event_type, payload))

    # A refuse-at-start guard that never refuses: the suite must run the loop
    # here, whatever the operating checkout's position against its remote.
    def refuse_none() -> object:
        return None

    sink = _recording_sink(trace_path)
    loop = BoardLoop(
        # The documented end-to-end seam (local:<dir>), read through the board
        # wiring the work and start commands use (issue #3850).
        fetch=lambda: board_wiring.fetch_open_issues(f"local:{board_dir}"),
        deliver=deliver,
        on_event=lambda event_type, payload: (on_event(event_type, payload), sink(event_type, payload)),
        check_checkout=check_checkout if check_checkout is not None else refuse_none,
    )
    loop.run_once()
    return Trail(events)


__all__ = ["TRAIL_EVENT_TYPES", "Trail", "build_backlog", "read_trace", "run_loop"]
