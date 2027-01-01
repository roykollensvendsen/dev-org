"""The service draws windows and journals the loop without the loop's wiring (issue #4488).

One import of the loop wiring took the merge pass, and all it is built from,
along to every module that uses the service. These tests keep it out.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import types
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import propagation
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring, delivery_work_wiring
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import loop_events, service, tmux_view
from dev_org.service.loop.loop_control import start
from dev_org.service.loop.loop_wiring import merge_pass
from dev_org.service.loop.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: The package root: the service module sits in its layer and domain folders (ADR-DEV-047).
PACKAGE = pathlib.Path(service.__file__).parents[2]


def _loaded_by(module: str) -> set[str]:
    """Every dev-org module a fresh interpreter has loaded after importing ``module``."""
    script = f"import sys, {module}; print(*sys.modules, sep='\\n')"
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    return {name for name in done.stdout.splitlines() if name.startswith("dev_org")}


def _wiring(names: set[str]) -> list[str]:
    """The loop wiring's own modules among ``names``."""
    return sorted(name for name in names if name.startswith("dev_org.service.loop.loop_wiring"))


@pytest.mark.parametrize("module", ["dev_org.service.loop.tmux_view", "dev_org.service.loop.loop_events"])
def test_the_new_modules_load_neither_the_wiring_nor_the_service(module: str) -> None:
    """Criterion 1: the window functions and the loop's journal stand on their own."""
    loaded = _loaded_by(module)

    assert module in loaded
    assert _wiring(loaded) == []
    assert "dev_org.service.loop.service" not in loaded


def test_the_loop_wiring_uses_the_moved_functions() -> None:
    """Criterion 1: the wiring keeps no copy of its own."""
    assert vars(loop_tmux)["tmux_view"] is tmux_view
    assert vars(merge_pass)["loop_events"] is loop_events
    assert not hasattr(loop_tmux, "apply_tmux_view")
    assert not hasattr(merge_pass, "loop_event_sink")
    assert vars(delivery_wiring)["apply_tmux_view"] is tmux_view.apply_tmux_view
    assert vars(delivery_wiring)["record_session_start"] is tmux_view.record_session_start


def test_the_service_loads_no_loop_wiring() -> None:
    """Criterion 2: importing the service leaves the merge pass and its wiring unloaded."""
    loaded = _loaded_by("dev_org.service.loop.service")

    assert "dev_org.service.loop.service" in loaded
    assert _wiring(loaded) == []


def test_one_look_journals_without_the_services_merge_pass(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2: ``dev-org start --once`` writes its events though the service offers no merge pass."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [])
    monkeypatch.setattr(delivery_work_wiring, "delivery_work_measure", lambda _repo: None)
    monkeypatch.setattr(start, "_load_limits", lambda: types.SimpleNamespace(running_at_once=1))

    class Loop:
        """A stand-in for the board loop that journals one event and chooses nothing."""

        def __init__(self, *, on_event: Callable[[str, dict[str, object]], None], **_parts: object) -> None:
            self.on_event = on_event

        def run_once(self) -> None:
            self.on_event("loop.no_eligible", {"open": []})

    parts: Any = types.SimpleNamespace(
        make_loop=Loop,
        measure_delivery=lambda _repo: None,
        stuck_prs=lambda _repo: list,
        ensure_labels=lambda _repo: (),
    )
    look = vars(start)["_start_once_default"]

    deliver = delivery_wiring.deliver_issue
    assert look(argparse.Namespace(repo="owner/repo"), lambda: None, deliver, parts) == 0

    lines = (tmp_path / "follow.jsonl").read_text(encoding="utf-8").splitlines()
    # The look's own event sits between the loop's start and its stop (CLI-R39).
    assert [json.loads(line)["event_type"] for line in lines] == [
        "loop.started",
        "loop.no_eligible",
        "loop.stopped",
    ]


def test_the_old_import_would_raise_the_propagation_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 3: the coupling measure sees no such import, and putting it back would cost more."""
    count_reach = propagation.reach
    graph: dict[str, set[str]] = {}

    def keep_graph(adjacency: Mapping[str, Iterable[str]], modules: Iterable[str]) -> dict[str, int]:
        graph.update({name: set(targets) for name, targets in adjacency.items()})
        return count_reach(adjacency, modules)

    monkeypatch.setattr(propagation, "reach", keep_graph)
    measured = quality.measure(PACKAGE, adapter=PythonAdapter())
    names = [row["module"] for row in measured["modules"]]
    assert "service.loop.loop_wiring" in names
    assert "service.loop.loop_wiring" not in graph["service.loop.service"]

    with_old_import = graph | {
        "service.loop.service": graph["service.loop.service"] | {"service.loop.loop_wiring"}
    }
    old_cost = propagation.cost(count_reach(with_old_import, names).values(), len(names))

    assert old_cost is not None
    assert measured["system"]["propagation_cost"] < old_cost
