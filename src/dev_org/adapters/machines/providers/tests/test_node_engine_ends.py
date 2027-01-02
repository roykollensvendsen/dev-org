"""Each ending of an attempt on a rented node leaves no engine running there (DEL-R57, issue #6838).

The attempt's steps run with a fake node whose engines live in memory. An
attempt that ends in time, fails, or is stopped asks the node to end its
engine and keeps the answer. A node that does not answer leaves the end not
confirmed, and the next look asks again until the node answers.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.machines.providers.execution import FakeNode
from dev_org.adapters.machines.providers.node_engine_end import (
    CONFIRMED,
    NOT_CONFIRMED,
    NodeUnreachableError,
    SSHNodeEngines,
)
from dev_org.foundation.state.created_things import CreatedThings
from dev_org.service.delivery.attempts.finish import finish_attempt
from dev_org.service.delivery.attempts.node_end import end_unconfirmed
from dev_org.service.delivery.attempts.steps import _STEP_WRITERS, SeamedLook, Seams, _Played

if TYPE_CHECKING:
    import pathlib

NOW = datetime(2027, 1, 2, 9, 0, tzinfo=UTC)
NODE = "targon"


class _GitHub:
    """A GitHub side that pushes and opens pull request #41."""

    def push(self, _workspace: pathlib.Path, _branch: str) -> str:
        """The pushed commit."""
        return "abc1234"

    def open_pr(self, **_fields: object) -> str:
        """The new pull request's number."""
        return "41"


class _Board:
    """A board that takes every card write."""

    def write_card(self, _number: int, _column: str, _line: str) -> None:
        """Take the write."""


@dataclass
class _Rig:
    """One look over a fake node, with the attempts it keeps."""

    look: SeamedLook
    node: FakeNode
    attempts: dict[str, dict[str, Any]]


def _rig(tmp_path: pathlib.Path, *, phase: str = "engine") -> _Rig:
    """A look on the rented node, with issue 17's engine running there."""
    node = FakeNode(NODE)
    node.start_engine("17")
    seams = Seams(
        board=cast("Any", _Board()),
        github=cast("Any", _GitHub()),
        engine=cast("Any", SimpleNamespace(engine_name="scripted")),
        clock=lambda: NOW,
        stops=(),
        identity=("dev-org", "dev-org@example.com"),
        finish=lambda *_: None,
        check=lambda *_: None,
        node_engines=node,
    )
    look = SeamedLook(
        seams=seams,
        workspace=tmp_path,
        now=NOW,
        emit=lambda *_args, **_fields: None,
        found=[],
        created=CreatedThings(tmp_path),
        node=NODE,
    )
    state: dict[str, Any] = {"attempt": 1, "phase": phase, "branch": "devorg/17-x", "node": NODE}
    return _Rig(look=look, node=node, attempts={"17": state})


def _die(rig: _Rig) -> None:
    """Play the engine step that fails the attempt."""
    result = SimpleNamespace(step=SimpleNamespace(at=NOW))
    _STEP_WRITERS["die"](_Played("17", rig.attempts["17"], rig.look, result))


def _finish(rig: _Rig) -> None:
    """End the attempt in time: push and open its pull request."""
    finish_attempt("17", rig.attempts["17"], rig.look, github=cast("Any", _GitHub()))


def _stop(rig: _Rig) -> None:
    """End the attempt as ``dev-org stop`` does, then let the next look run."""
    rig.attempts["17"]["phase"] = "stopped"
    end_unconfirmed(rig.attempts, rig.look)


@pytest.mark.parametrize("ending", [_finish, _die, _stop], ids=["in-time", "failed", "stopped"])
def test_each_ending_leaves_no_engine_on_the_node(tmp_path: pathlib.Path, ending: Any) -> None:
    """In time, failed or stopped: the node runs no engine after, and the record says it confirmed."""
    rig = _rig(tmp_path)
    ending(rig)
    assert rig.node.running() == frozenset()
    assert rig.attempts["17"]["node_end"]["outcome"] == CONFIRMED
    assert rig.attempts["17"]["node_end"]["node"] == NODE


def test_an_unreachable_node_is_asked_again_at_the_next_look(tmp_path: pathlib.Path) -> None:
    """A node that does not answer is recorded as not confirmed, and the next looks ask until it answers."""
    rig = _rig(tmp_path)
    rig.node.reachable = False
    _die(rig)
    assert rig.attempts["17"]["node_end"]["outcome"] == NOT_CONFIRMED
    assert rig.node.running() == frozenset({"17"})
    end_unconfirmed(rig.attempts, rig.look)
    assert rig.attempts["17"]["node_end"]["outcome"] == NOT_CONFIRMED
    rig.node.reachable = True
    end_unconfirmed(rig.attempts, rig.look)
    assert rig.attempts["17"]["node_end"]["outcome"] == CONFIRMED
    assert rig.node.running() == frozenset()


def test_a_gone_record_or_a_running_attempt_is_not_asked(tmp_path: pathlib.Path) -> None:
    """An attempt still in its engine phase, or on the hub itself, leaves the node alone."""
    rig = _rig(tmp_path)
    end_unconfirmed(rig.attempts, rig.look)
    rig.attempts["18"] = {"phase": "done", "node": "local"}
    end_unconfirmed(rig.attempts, rig.look)
    assert rig.node.running() == frozenset({"17"})
    assert "node_end" not in rig.attempts["17"]
    assert "node_end" not in rig.attempts["18"]


def _ssh_answer(code: int) -> SSHNodeEngines:
    """An ssh ender whose run gives back the exit code."""

    def run(words: list[str], **_options: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(words, code, stdout="", stderr="ssh: connect timed out")

    return SSHNodeEngines(lambda issue: f"pkill -f {issue}", run=run)


@pytest.mark.parametrize("code", [0, 1])
def test_ssh_confirms_a_stopped_or_absent_engine(code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stop line ended the engine, or found none running: both confirm the end."""
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/ssh")
    _ssh_answer(code).end_engine(NODE, "17")


def test_ssh_that_cannot_reach_the_node_is_not_confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exit 255 from ssh means the node did not answer."""
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/ssh")
    with pytest.raises(NodeUnreachableError, match="cannot be reached"):
        _ssh_answer(255).end_engine(NODE, "17")
