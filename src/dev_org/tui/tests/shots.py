"""Where the picture tests save the screens they draw (issue #1947).

The committed pictures under ``docs/design/tui-demo/shots/real/`` are what a
person and the likeness check compare. A plain test run writes its pictures
into a temporary folder, so the checks leave the working tree clean; set
``DEVORG_UPDATE_SHOTS=1`` to write the committed pictures anew.
"""

from __future__ import annotations

import functools
import os
import pathlib
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[4]
#: The committed pictures, read by the PR picture tool and the likeness check.
COMMITTED = ROOT / "docs" / "design" / "tui-demo" / "shots" / "real"
#: The setting that lets a run write over the committed pictures.
UPDATE_SETTING = "DEVORG_UPDATE_SHOTS"


def updating() -> bool:
    """True when this run is meant to refresh the committed pictures."""
    return os.environ.get(UPDATE_SETTING) == "1"


@functools.cache
def _held() -> tempfile.TemporaryDirectory[str]:
    # Held for the whole run and removed when the run ends (issue #4644).
    return tempfile.TemporaryDirectory(prefix="dev-org-shots-")


def scratch() -> pathlib.Path:
    """The run's own picture folder, removed when the test run ends (issue #4644)."""
    return pathlib.Path(_held().name)


def folder() -> pathlib.Path:
    """The folder a picture test writes into: the committed one only when updating."""
    target = COMMITTED if updating() else scratch()
    target.mkdir(parents=True, exist_ok=True)
    return target
