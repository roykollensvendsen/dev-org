"""Rerun a leak's suspects alone when the session ends (issue #5211, DEL-R38).

A change only the folder snapshot saw, with more than one suspect, is handed to
``scripts/rerun_suspects.py``: each suspect runs alone, limited in time, in a
temporary home. Its answer goes into the same session report.
"""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import live_state_writes

if TYPE_CHECKING:
    from types import ModuleType

#: Set in a rerun's environment, so the rerun's own session never reruns again.
RERUN_ENV = "DEV_ORG_SUSPECT_RERUN"

#: The seconds each suspect may run alone.
TIMEOUT = 120.0

Rerun = Callable[[Path, list[str], float], list[str]]

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "rerun_suspects.py"


def rerun_unpinned(rerun: Rerun | None = None, timeout: float = TIMEOUT) -> int:
    """Rerun the suspects of every unpinned change and record each answer; return how many were rerun."""
    found = live_state_writes.unpinned()
    if not found or os.environ.get(RERUN_ENV):
        return 0
    run = rerun or script_rerun()
    for record in found:
        writers = run(Path(record.path), live_state_writes.suspect_names(record), timeout)
        live_state_writes.name_rerun(record.path, writers)
    return len(found)


def script_rerun() -> Rerun:
    """The ``rerun`` function of ``scripts/rerun_suspects.py``."""
    rerun: Rerun = script_module().rerun
    return rerun


def script_module() -> ModuleType:
    """``scripts/rerun_suspects.py`` loaded from its file, since ``scripts/`` is no package."""
    spec = importlib.util.spec_from_file_location("rerun_suspects", _SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
