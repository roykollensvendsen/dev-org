"""The suite's guard on the operator's log store and kept file (LOG-R9).

The session fixture in ``conftest.py`` takes a snapshot of the operator's
log before the suite and compares it after; this module holds that
comparison so a test can show it still catches a write (issue #1402).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import KEPT_FILENAME, STORE_FILENAME

if TYPE_CHECKING:
    from pathlib import Path

NAMES = (STORE_FILENAME, KEPT_FILENAME)


def snapshot(place: Path) -> dict[str, bytes | None]:
    """Each operator log file's bytes, or None when it does not exist."""
    taken: dict[str, bytes | None] = {}
    for name in NAMES:
        try:
            taken[name] = (place / name).read_bytes()
        except FileNotFoundError:
            taken[name] = None
    return taken


def changed(place: Path, before: dict[str, bytes | None]) -> list[str]:
    """The log files whose bytes differ from ``before``, in a fixed order."""
    after = snapshot(place)
    return [name for name in NAMES if before[name] != after[name]]
