"""Read the snapshot-only changes the working copies' test sessions reported, by day (issue #5062).

Each check a delivery runs leaves its session report in the working copy's
own temporary folder, ``<work>/<project>/<slug>/.devorg/tmp/pytest-of-*/``.
The counting stays in ``scripts/snapshot_leak_count.py`` (issue #5024); this
step loads that script from the checkout, counts each working copy's folder,
and hands the days to the sandbox rule in ``core/flow/sandbox_due.py`` as one
``dev-org.snapshot-leaks.v1`` document. A missing script or an unreadable
folder gives None, and the rule then does nothing.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType

#: The checkout's scripts folder, beside the ``src`` folder this package lives in.
SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"

#: The count script, and the script it reads the report lines with.
SCRIPT = "snapshot_leak_count"
READER = "leak_count"

#: Where, under the work folder, a working copy's test sessions leave their reports.
REPORT_FOLDERS = "*/*/.devorg/tmp"

#: What a read that fails raises; none of them may stop the loop.
FAILURES = (OSError, ValueError, ImportError, AttributeError, KeyError)


def _load(scripts: Path, name: str) -> ModuleType | None:
    """The script ``<scripts>/<name>.py`` as a module under its own name, or None without it."""
    path = scripts / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path) if path.is_file() else None
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    # The count script imports its reader by name, so the reader is registered first.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def count_days(script: ModuleType, work: Path) -> list[object]:
    """The days the script counts in every working copy's report folder."""
    days: list[object] = []
    for folder in sorted(work.glob(REPORT_FOLDERS)):
        days += json.loads(script.as_json(script.count(folder)))["days"]
    return days


def leak_counts(work: Path, scripts: Path = SCRIPTS) -> Callable[[], dict[str, object] | None]:
    """A reader of the days with snapshot-only changes under ``work``, for the sandbox rule."""

    def counts() -> dict[str, object] | None:
        try:
            script = _load(scripts, SCRIPT) if _load(scripts, READER) is not None else None
            return None if script is None else {"schema": script.SCHEMA, "days": count_days(script, work)}
        except FAILURES:
            return None

    return counts


__all__ = ["REPORT_FOLDERS", "SCRIPTS", "count_days", "leak_counts"]
