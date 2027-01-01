"""No engine process runs once the pull request opens (DEL-R3, issue #5618).

A delivery that has opened its pull request only waits for GitHub's checks.
An engine left behind then costs money and can still change files. Each test
here runs one whole delivery through the real adapter, with a stand-in
engine: a small Python program that speaks the engine's protocol, commits a
prepared change and starts a helper process of its own. The stand-in for
GitHub looks at both processes at the moment the pull request is opened.
"""

from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys
import time
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.acp.process import END_LIMIT_S
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import FakeBoard, FakeGateway, FakeGit, _git

if TYPE_CHECKING:
    import pytest

#: Room for a loaded test machine on top of the stated time.
_SLACK_S = 5.0

#: The stand-in engine. ``argv``: the folder for its notes, and ``polite`` or ``stubborn``.
#: A stubborn one ignores both the closed connection and the request to end,
#: and so does its helper, which inherits the ignored signal.
_ENGINE = """
import json, os, pathlib, signal, subprocess, sys, time

notes, manner = pathlib.Path(sys.argv[1]), sys.argv[2]
if manner == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)


def git(*args):
    subprocess.run(["git", *args], cwd=workspace, check=True, stdout=subprocess.DEVNULL)


def work():
    if (notes / "pids.json").exists():
        return
    helper = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdin=subprocess.DEVNULL,  # it holds the engine's own output open, as a real helper may
    )
    (notes / "pids.json").write_text(json.dumps({"engine": os.getpid(), "helper": helper.pid}))
    (pathlib.Path(workspace) / "docs" / "proof.md").write_text("Made by the stand-in engine.\\n")
    git("add", "docs/proof.md")
    git("commit", "-q", "-m", "docs: Prove the engine ends before the pull request")


for line in sys.stdin:
    call = json.loads(line)
    if "id" not in call:
        continue
    result = {}
    if call["method"] == "initialize":
        result = {"protocolVersion": 1}
    elif call["method"] == "session/new":
        workspace, result = call["params"]["cwd"], {"sessionId": "stand-in"}
    elif call["method"] == "session/prompt":
        work()
        result = {"stopReason": "end_turn"}
    print(json.dumps({"jsonrpc": "2.0", "id": call["id"], "result": result}), flush=True)

(notes / "asked-to-end").write_text(str(time.monotonic()))
if manner == "stubborn":
    time.sleep(120)
"""


def _running(pid: int) -> bool:
    """Whether ``pid`` still runs; a zombie has ended and only waits to be collected."""
    try:
        stat = pathlib.Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] not in ("Z", "X")


@dataclass
class _Seen:
    """What one delivery showed: the stand-in's processes, and which ran at the opening."""

    notes: pathlib.Path
    running_at_opening: list[list[str]] = field(default_factory=list)
    session_over_at: float = 0.0

    def pids(self) -> dict[str, int]:
        """The process ids the stand-in engine wrote down itself."""
        pids: dict[str, int] = json.loads((self.notes / "pids.json").read_text())
        return pids

    def running(self) -> list[str]:
        """Which of the stand-in's processes run now."""
        return [name for name, pid in self.pids().items() if _running(pid)]

    def end_time_s(self) -> float:
        """How long dev-org took from its first request to end until the session was over."""
        return self.session_over_at - float((self.notes / "asked-to-end").read_text())


class _WatchingGateway(FakeGateway):
    """The stand-in for GitHub, which looks at the processes as the pull request opens."""

    seen: _Seen

    def open_pr(self, **fields: object) -> str:
        """Note what still runs, then open the pull request."""
        self.seen.running_at_opening.append(self.seen.running())
        return super().open_pr(**fields)  # type: ignore[arg-type]


class _TimedAdapter(AcpAdapter):
    """The real adapter, noting when it hands the delivery back."""

    seen: _Seen

    def deliver_issue(self, *args: object, **kwargs: object) -> str:
        """Deliver as the real adapter does, then note the time."""
        try:
            return super().deliver_issue(*args, **kwargs)  # type: ignore[arg-type]
        finally:
            self.seen.session_over_at = time.monotonic()


def _workspace(folder: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    (folder / "docs").mkdir(parents=True)
    (folder / "docs" / "README.md").write_text("Docs root.\n")
    _git(folder, "init", "-b", "main")
    _git(folder, "config", "user.email", "test@dev-org.local")
    _git(folder, "config", "user.name", "dev-org test")
    _git(folder, "add", ".")
    _git(folder, "commit", "-m", "init")
    return folder


def _end_own(seen: _Seen) -> None:
    """End what a failing delivery left, by the process ids the stand-in wrote down."""
    if not (seen.notes / "pids.json").exists():
        return
    for pid in seen.pids().values():
        with suppress(OSError):
            os.kill(pid, signal.SIGKILL)


def _program(args: object) -> str:
    """The name of the program a command starts, also behind ``env``."""
    words = [str(word) for word in args] if isinstance(args, (list, tuple)) else str(args).split()
    names = [pathlib.Path(word).name for word in words]
    return names[1] if names[0] == "env" else names[0]


def _deliver(tmp_path: pathlib.Path, manner: str) -> _Seen:
    """Run one delivery with the stand-in engine, to its opened pull request."""
    notes = tmp_path / "notes"
    notes.mkdir()
    script = tmp_path / "stand_in_engine.py"
    script.write_text(_ENGINE)
    seen = _Seen(notes)
    gateway = _WatchingGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    gateway.seen = seen
    engine = _TimedAdapter(
        command=sys.executable,
        acp_args=(str(script), str(notes), manner),
        version="test",
        scratch_root=tmp_path / "scratch",
    )
    engine.seen = seen
    runner = DeliveryRunner(
        workspace=_workspace(tmp_path / "repo"),
        gateway=gateway,
        engine=engine,
        engine_budget_s=60,
        verify_commands=(),
    )
    try:
        runner.deliver(external_id="GH-77")
    finally:
        _end_own(seen)
    return seen


def test_the_engine_and_its_helper_have_ended_when_the_pull_request_opens(tmp_path: pathlib.Path) -> None:
    """AC1: neither the engine nor the process it started runs as the pull request opens."""
    seen = _deliver(tmp_path, "polite")

    assert seen.running_at_opening == [[]]


def test_an_engine_that_ignores_the_request_to_end_is_ended_in_time(tmp_path: pathlib.Path) -> None:
    """AC2: a stubborn engine and helper are ended within the stated time, before the opening."""
    seen = _deliver(tmp_path, "stubborn")

    assert seen.running_at_opening == [[]]
    assert seen.end_time_s() <= END_LIMIT_S + _SLACK_S


def test_only_the_stand_ins_own_processes_are_started_and_stopped(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: no real engine starts, and every signal goes to a process id of the stand-in."""
    programs: set[str] = set()
    signalled: set[int] = set()
    start, kill, killpg = subprocess.Popen.__init__, os.kill, os.killpg

    def noted_start(self: subprocess.Popen[bytes], args: object, *rest: object, **kwargs: object) -> None:
        programs.add(_program(args))
        start(self, args, *rest, **kwargs)  # type: ignore[call-overload]

    def noted_kill(pid: int, sig: int) -> None:
        if sig:  # signal 0 only asks whether a process lives
            signalled.add(pid)
        kill(pid, sig)

    def noted_killpg(pgid: int, sig: int) -> None:
        signalled.add(pgid)
        killpg(pgid, sig)

    monkeypatch.setattr(subprocess.Popen, "__init__", noted_start)
    monkeypatch.setattr(os, "kill", noted_kill)
    monkeypatch.setattr(os, "killpg", noted_killpg)

    seen = _deliver(tmp_path, "stubborn")

    # Only git and the stand-in's own Python: no real engine, and no pkill that stops by name.
    assert programs == {"git", pathlib.Path(sys.executable).name}
    assert signalled
    assert signalled <= set(seen.pids().values())
