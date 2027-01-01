"""The operator's pause for planned work: ``dev-org pause`` and ``dev-org resume`` (issue #6640).

``dev-org stop`` stops the loop, but the night watch starts a loop that is not
running on its next round. A pause is a stop the watch honours: ``pause``
stops the loop as ``stop`` does and writes a record naming the reason, and
while the record exists the watch starts no loop. ``resume`` removes the
record and starts the loop again, so the watch's next round runs it.

The record is one JSON object in the shared state folder, read by the watch
(``scripts/night-watch-pause.sh``) and by ``dev-org status``.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import argparse
    from pathlib import Path


@dataclass(frozen=True)
class Pause:
    """One pause the operator asked for: why, and since when."""

    reason: str
    since: datetime | None


def read_pause(path: Path | None = None) -> Pause | None:
    """The pause that holds now, or None; an unreadable record still pauses, for an unknown reason."""
    place = path or forms.loop_pause_path()
    try:
        text = place.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        record = json.loads(text)
    except ValueError:
        record = {}
    if not isinstance(record, dict):
        record = {}
    return Pause(reason=str(record.get("reason") or "reason unknown"), since=_when(record.get("since")))


def _when(value: object) -> datetime | None:
    """The record's time as a datetime, or None when it names none."""
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def pause(args: argparse.Namespace) -> int:
    """``dev-org pause --reason TEXT``: stop the loop and keep it stopped past the night watch."""
    reason = " ".join(str(getattr(args, "reason", None) or "").split())
    if not reason:
        sys.stderr.write("dev-org pause: say why with --reason TEXT\n")
        return 2
    place = forms.loop_pause_path()
    place.parent.mkdir(parents=True, exist_ok=True)
    record = {"reason": reason, "since": datetime.now(UTC).isoformat(timespec="seconds")}
    place.write_text(json.dumps(record, ensure_ascii=True) + "\n", encoding="utf-8")
    loop_control.stop_loop(args, by="dev-org pause")
    sys.stdout.write(f"dev-org pause: paused: {reason}\n  the night watch starts no loop until\n")
    sys.stdout.write("  dev-org resume\n")
    return 0


def resume(args: argparse.Namespace) -> int:
    """``dev-org resume``: lift the pause and start the loop, so the night watch runs it again.

    With no pause there is nothing to lift: it changes nothing and exits 0,
    as ``stop`` does on a stopped loop, and names ``start`` for a stopped one.
    """
    place = forms.loop_pause_path()
    if not place.exists():
        sys.stdout.write("dev-org resume: the loop is not paused; nothing changed\n  dev-org start\n")
        return 0
    place.unlink(missing_ok=True)
    return loop_control.start_loop(args)
