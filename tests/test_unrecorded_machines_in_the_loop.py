"""The running loop ends a TrajRL machine dev-org lost track of (DEL-R57, issue #6662).

The loop's merge step, the sweep, the trace reader and the TrajRL adapter are
the real ones. The TrajRL program is the fake that the place's own tests use.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import string
from typing import TYPE_CHECKING

import pytest
from tests import test_merge_step_wiring, test_trajrl_place

from dev_org.adapters.agents.sandbox.trajrl_adapter import machine_mark
from dev_org.entries.commands.merge import merge_step_wiring
from dev_org.foundation.state.trace_records import rented_rows
from dev_org.service import settings

if TYPE_CHECKING:
    import pathlib

    from tests.test_trajrl_place import _Rig

rig = test_trajrl_place.rig  # a checkout, the settings and the fake TrajRL program
ran = test_merge_step_wiring.ran  # the merge step's GitHub parts, each a stand-in that notes it ran


@pytest.fixture
def trace(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """The loop's trace, with something in it but no rental."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    path = tmp_path / "follow.jsonl"
    path.write_text('{"event_type": "loop.started", "payload": {}}\nbroken "place.rented"\n')
    return path


def _runs(rig: _Rig, *names: str) -> None:
    for name in names:
        (rig.folder / "rooms" / name).mkdir(parents=True)


def _look() -> list[dict[str, object]]:
    """One look of ``dev-org work``, and what it told about rented places."""
    told: list[dict[str, object]] = []

    def on_event(kind: str, payload: dict[str, object]) -> None:
        if kind.startswith("place."):
            told.append({"kind": kind, **payload})

    def board(_repo: str) -> object:
        return object()

    args = argparse.Namespace(repo="owner/repo", loop=False)
    step, _ = merge_step_wiring.step_and_timer(args, on_event, board, board)
    assert step is not None
    step()
    return told


def test_one_look_ends_only_the_lost_machine(rig: _Rig, ran: list[str], trace: pathlib.Path) -> None:
    """Of four running machines, only the one with this hub's mark and no record goes."""
    lost, known = f"{machine_mark()}lost1", f"{machine_mark()}known"
    _runs(rig, lost, known, "dev-org-?ther-hub", "web")
    with trace.open("a") as file:
        file.write(json.dumps(rented_rows.rented_row("trajrl", known, "GH-1")) + "\n")
    [told] = _look()
    assert (told["kind"], told["place"], told["machine"]) == ("place.returned", "trajrl", lost)
    assert "no record" in str(told["why"])
    assert sorted(room.name for room in rig.machines()) == sorted([known, "dev-org-?ther-hub", "web"])
    assert "merge pass" in ran


def test_a_look_that_cannot_read_ends_nothing_and_still_merges(
    rig: _Rig, ran: list[str], trace: pathlib.Path
) -> None:
    """Without its trace dev-org knows no machine's record, so every one is left running."""
    _runs(rig, f"{machine_mark()}lost1")
    trace.unlink()
    [told] = _look()
    assert told["kind"] == "place.unread"
    assert len(rig.machines()) == 1
    assert "merge pass" in ran


def test_a_machine_named_before_the_marks_is_left_alone(
    rig: _Rig, ran: list[str], trace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Old names were eight hex digits; no hub's mark can start one, so no look ends it."""
    old = "dev-org-" + hashlib.sha256(b"an old key").hexdigest()[:8]
    _runs(rig, old)
    assert trace.exists()
    assert _look() == []
    assert [room.name for room in rig.machines()] == [old]
    assert "merge pass" in ran
    for hub in range(200):
        monkeypatch.setenv("DEVORG_CONFIG_DIR", str(trace.parent / f"hub {hub}"))
        assert machine_mark()[len("dev-org-")] not in string.hexdigits


def test_a_hub_that_rents_nothing_asks_nobody(rig: _Rig, ran: list[str], trace: pathlib.Path) -> None:
    """Without a ``[trajrl]`` table in the settings no program is run and nothing is said."""
    assert trace.exists()
    settings.PROJECT_SETTINGS_FILE.write_text("")
    assert _look() == []
    assert rig.calls() == []
    assert "merge pass" in ran


def test_a_rented_machine_carries_the_mark_of_the_hub_that_made_it(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Hubs may share one account, so a real delivery's machine is told apart by its name."""
    assert rig.deliver() == 0
    [rented] = [row["payload"] for row in rig.rows if row.get("event_type") == rented_rows.RENTED]
    assert isinstance(rented, dict)
    name = str(rented["machine"])
    assert name.startswith(machine_mark())
    assert len(name) == len("dev-org-12345678")  # no longer than the names TrajRL is known to take
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "another hub"))
    assert not name.startswith(machine_mark())
