"""The service runs without the loop wiring (issue #4488, part of epic #1608).

The service once imported the loop wiring for three small functions, and took
the merge pass and all its wiring along to every module that uses the service.
The functions are now in ``dev_org.tmux_view`` and ``dev_org.loop_events``.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import types
from typing import TYPE_CHECKING

import pytest
from tests.test_architecture import SRC, _dev_org_targets

from dev_org import board_wiring, delivery_work_wiring, loop_events, service, tmux_view
from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import measure as quality
from dev_org.loop_control import start
from dev_org.loop_wiring import merge_pass
from dev_org.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    from pathlib import Path

WIRING = "dev_org.loop_wiring"


def _loaded_by(module: str) -> set[str]:
    """Every dev_org module a fresh interpreter has loaded after importing ``module``."""
    code = f"import sys, {module}; print(*[m for m in sys.modules if m.startswith('dev_org')])"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    return set(done.stdout.split())


@pytest.mark.parametrize("module", ["dev_org.tmux_view", "dev_org.loop_events"])
def test_the_new_modules_load_neither_the_wiring_nor_the_service(module: str) -> None:
    """AC1: importing either module loads no loop wiring and no service."""
    loaded = _loaded_by(module)
    assert module in loaded
    assert not {name for name in loaded if name.startswith(WIRING) or name == "dev_org.service"}


def test_the_loop_wiring_uses_the_moved_functions_from_their_new_home() -> None:
    """AC1: the wiring reads both modules and keeps no copy of what moved."""
    assert vars(loop_tmux)["tmux_view"] is tmux_view
    assert vars(merge_pass)["loop_events"] is loop_events
    assert not hasattr(loop_tmux, "apply_tmux_view")
    assert not hasattr(merge_pass, "loop_event_sink")


def test_the_service_never_reaches_the_loop_wiring() -> None:
    """AC2: neither a direct import nor one further down brings the merge pass in."""
    named = {name for name in _dev_org_targets(SRC / "service.py") if name.startswith(WIRING)}
    assert not named
    assert not {name for name in _loaded_by("dev_org.service") if name.startswith(WIRING)}


def test_one_look_sends_its_events_to_the_loop_event_sink(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: ``dev-org start --once`` takes its sink from the seams, not through the merge pass."""
    assert vars(service)["loop_event_sink"] is loop_events.loop_event_sink
    built: dict[str, object] = {}

    def board_loop(**kwargs: object) -> types.SimpleNamespace:
        built.update(kwargs)
        return types.SimpleNamespace(run_once=lambda: None)

    def sink(_kind: str, _payload: dict[str, object]) -> None:
        """Stand in for the real sink."""

    monkeypatch.setattr(service, "_loop_startup_cleanup", lambda: None)
    monkeypatch.setattr(service, "_loop_disk_pause_reason", lambda: None)
    monkeypatch.setattr(service, "BoardLoop", board_loop)
    monkeypatch.setattr(service, "loop_event_sink", lambda: sink)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [])
    monkeypatch.setattr(delivery_work_wiring, "delivery_work_measure", lambda _repo: None)
    look = vars(start)["_start_once_default"]
    assert look(argparse.Namespace(repo="owner/repo", max_concurrent=1), service) == 0
    assert built["on_event"] is sink


def test_the_old_import_would_raise_the_propagation_cost(tmp_path: Path) -> None:
    """AC3: with the old import put back, a change spreads further through the system."""
    old = tmp_path / "dev_org"
    shutil.copytree(SRC, old, ignore=shutil.ignore_patterns("__pycache__"))
    with (old / "service.py").open("a", encoding="utf-8") as handle:
        handle.write("\nfrom dev_org.loop_wiring import merge_pass\n")
    before, after = (
        quality.measure(root, adapter=PythonAdapter())["system"]["propagation_cost"] for root in (old, SRC)
    )
    assert after < before
