"""The one loop lock, the shared forms, and stopping across generations (t-GH-431).

This test carries the acceptance criteria of t-GH-431 (epic #198): GEN-R36's
one loop lock that names the version and makes ``dev-org start`` refuse while
the lock names a live loop of another generation or an attempt of it still
runs — GEN-E8 as the test — and GEN-R37's one form for the state every
generation keeps, with each generation able to stop the other's loop and a
stop written only when the lock's record proves dev-org started the live
process (DEL-R36). A candidate's temporary home, whose two folders of DEL-R28
are moved by ``XDG_STATE_HOME`` (GEN-R44), must never be in the way of the
parent's lock (GEN-R31, GEN-R33).

The lock and the forms live under :mod:`dev_org.core.board.loop.loop_lock` and
:mod:`dev_org.foundation.state.forms`; the start refusal and the stop command route
through them (commands/start.py, commands/stop.py, loop_start.start_once).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

from dev_org.core.board.loop import loop_lock
from dev_org.core.board.loop.loop_lock import LoopLock
from dev_org.foundation.state import forms
from dev_org.foundation.state.generations import generation_of_version
from dev_org.service.board import look_wiring
from dev_org.service.delivery import delivery_wiring
from dev_org.service.loop.loop_control import start as loop_start

# -- GEN-R36: the one loop lock, one file, and it names the version


def test_the_one_lock_is_the_state_folder_file_and_names_the_version(tmp_path):
    """GEN-R36 / DEL-R28: the lock is ``STATE_DIR/loop.lock`` and holds the version."""
    lock = loop_lock.write("2.0.0", root=tmp_path)
    assert lock.version == "2.0.0"
    assert forms.loop_lock_path(tmp_path) == tmp_path / "loop.lock"
    assert (tmp_path / "loop.lock").is_file()
    # the version names the generation (GEN-R13)
    assert lock.generation == 2
    assert generation_of_version("2.0.0") == 2


def test_the_lock_is_readable_back_whole(tmp_path):
    """The write is atomic and reads back the same record."""
    loop_lock.write("1.5.0", root=tmp_path, pid=42, started_at=datetime(2026, 12, 9, 9, 0, tzinfo=UTC))
    lock = loop_lock.read(tmp_path)
    assert lock is not None
    assert lock.version == "1.5.0"
    assert lock.pid == 42
    assert lock.generation == 1
    assert lock.started_at == datetime(2026, 12, 9, 9, 0, tzinfo=UTC)


def test_no_lock_reads_as_absent(tmp_path):
    """A start with no lock runs: nothing stands in its way (GEN-R36)."""
    assert loop_lock.read(tmp_path) is None
    assert loop_lock.refuse("2.0.0", root=tmp_path) is None


# -- GEN-E8 as the test: a start for one generation refuses a live loop of another


def _live() -> dict:  # liveness fakes that say "the pid is alive, ticks unknown"
    return {"pid_exists": lambda _p: True, "start_ticks": lambda _p: None}


def test_start_refuses_while_the_lock_names_a_live_loop_of_another_generation(tmp_path):
    """GEN-R36 / GEN-E8: a generation-2 start refuses a live generation mismatch."""
    # generation 1's loop is live, holding the board; the lock names version 1.x
    loop_lock.write("1.2.0", root=tmp_path, pid=1001)
    refusal = loop_lock.refuse("2.0.0", root=tmp_path, **_live())
    assert refusal is not None
    assert refusal.generation == 1  # it names the generation in the way
    # a start of generation 1 against a live generation-2 loop is refused too
    loop_lock.write("2.0.0", root=tmp_path, pid=1001)
    refusal = loop_lock.refuse("1.0.0", root=tmp_path, **_live())
    assert refusal is not None
    assert refusal.generation == 2
    # and a start of the *same* generation is not a refusal here (DEL-R9 owns that)
    assert loop_lock.refuse("2.1.0", root=tmp_path, **_live()) is None


def test_the_refusal_names_the_generation_in_the_start_commands_exit_1(tmp_path, monkeypatch, capsys):
    """GEN-E8: ``dev-org start`` exits 1 and names the generation in its error."""
    # generation 2's loop is live: the lock names this running process, in the
    # state folder the start command reads (XDG_STATE_HOME, DEL-R28).
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    loop_lock.write("2.0.0", root=forms.state_dir(), pid=os.getpid())
    # a development checkout (version "unknown") belongs to generation 1 (GEN-R13)
    args = type("A", (), {"once": True, "dry_run": False, "repo": "x", "workspace": None})()
    run = delivery_wiring.deliver_issue
    code = loop_start.start_once(args, look_wiring.ATTEMPT_PARTS, lambda: None, run)
    assert code == 1
    out = capsys.readouterr().out
    assert "generation 2 still has a delivery running" in out
    assert "two loops never work the same board" in out


# -- the "attempt still runs" clause (GEN-R36)


def test_refuses_when_an_attempt_of_the_locked_generation_still_runs(tmp_path):
    """GEN-R36: a lock whose process is gone still refuses while a delivery runs."""
    loop_lock.write("1.0.0", root=tmp_path, pid=999999)  # the loop's process is gone

    def attempts_running() -> str:
        return "#13, attempt 1, since 09:21 CET"

    refusal = loop_lock.refuse("2.0.0", root=tmp_path, attempts_running=attempts_running)
    assert refusal is not None
    assert refusal.generation == 1
    assert refusal.running == "#13, attempt 1, since 09:21 CET"


def test_no_refusal_when_dead_lock_and_no_attempt_runs(tmp_path):
    """GEN-R36: a stale lock with no in-flight delivery is replaced, not a refusal."""
    loop_lock.write("1.0.0", root=tmp_path, pid=999999)  # dead pid
    assert loop_lock.refuse("2.0.0", root=tmp_path, attempts_running=lambda: None) is None


# -- staleness (DEL-R28): gone or reused processes leave a lock stale


def test_a_lock_whose_process_is_gone_is_stale(tmp_path):
    """DEL-R28: a lock naming a dead process is stale and is replaced."""
    loop_lock.write("1.0.0", root=tmp_path, pid=999999)
    assert loop_lock.is_stale(loop_lock.read(tmp_path))


def test_a_lock_whose_start_marker_differs_is_stale():
    """DEL-R28: a reused process id is detected by its start marker (field 22)."""
    lock = LoopLock(
        version="1.0.0",
        pid=1001,
        started_at=datetime(2026, 12, 9, 9, 0, tzinfo=UTC),
        start_ticks=111,
    )
    # the pid is alive now, but its start marker is different: the pid was reused
    assert not loop_lock.is_live(lock, pid_exists=lambda _p: True, start_ticks=lambda _p: 222)
    assert loop_lock.is_stale(lock, pid_exists=lambda _p: True, start_ticks=lambda _p: 222)


def test_a_live_lock_with_matching_start_marker_is_not_stale():
    """DEL-R28: matching pid and start marker mean the loop is live."""
    lock = LoopLock(
        version="1.0.0",
        pid=1001,
        started_at=datetime(2026, 12, 9, 9, 0, tzinfo=UTC),
        start_ticks=111,
    )
    assert loop_lock.is_live(lock, pid_exists=lambda _p: True, start_ticks=lambda _p: 111)


# -- a candidate's temporary home is not in the way (GEN-R31, GEN-R33, GEN-R36)


def test_a_candidate_temporary_home_never_sees_or_blocks_the_parent_lock(tmp_path):
    """GEN-R31 / GEN-R36: moving XDG_STATE_HOME (DEL-R28) isolates the lock."""
    parent, candidate = tmp_path / "parent", tmp_path / "candidate"
    # the parent's loop holds the real state folder
    loop_lock.write("1.0.0", root=parent, pid=1001)
    assert (parent / "loop.lock").is_file()
    # the candidate's two folders are its own (GEN-R44): no lock, no marker
    assert not (candidate / "loop.lock").exists()
    # the candidate's start sees no lock and is not in the way
    assert loop_lock.read(candidate) is None
    assert loop_lock.refuse("2.0.0", root=candidate) is None
    # and the parent's lock is untouched
    assert (parent / "loop.lock").is_file()


def test_the_state_dir_follows_xdg_state_home(monkeypatch, tmp_path):
    """DEL-R28: XDG_STATE_HOME moves the whole state folder, the lock included."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "home"))
    assert forms.state_dir() == tmp_path / "home" / "dev-org"
    assert forms.loop_lock_path() == tmp_path / "home" / "dev-org" / "loop.lock"
    assert forms.loop_stop_path() == tmp_path / "home" / "dev-org" / "loop-stop"


# -- GEN-R37: one shared form, each generation stops the other's loop


def test_every_generation_uses_the_one_form_for_names_and_paths():
    """GEN-R37: names and paths are defined here once and never drift."""
    assert forms.TMUX_SESSION == "devorg"
    assert forms.BRANCH_PREFIX == "devorg/"
    assert forms.branch(13, "two decimal prices") == "devorg/13-two-decimal-prices"
    # the state folder, the log and the working copies all hang off the one folder
    assert forms.log_dir().name == "log"
    assert forms.work_dir().name == "work"
    assert forms.repos_dir().name == "repos"


def test_stop_writes_the_shared_marker_only_when_the_record_proves_ownership(tmp_path):
    """GEN-R37 / DEL-R36: a live loop dev-org started gets a stop request.

    The stop request is the shared ``loop-stop`` marker in the state folder
    (DEL-R28), so a running loop of any generation finds it.
    """
    loop_lock.write("1.0.0", root=tmp_path, pid=1001)
    marker = forms.loop_stop_path(tmp_path)
    assert not marker.exists()
    assert loop_lock.stop(root=tmp_path, pid_exists=lambda _p: True, start_ticks=lambda _p: None)
    assert marker.is_file()


def test_stop_refuses_a_stale_lock(tmp_path):
    """DEL-R36: nothing is stopped when the lock names a dead or reused process."""
    loop_lock.write("1.0.0", root=tmp_path, pid=999999)  # the process is gone
    assert not loop_lock.stop(root=tmp_path, pid_exists=lambda _p: False)
    assert not forms.loop_stop_path(tmp_path).exists()


def test_stop_refuses_a_reused_process_id(tmp_path):
    """DEL-R36: a stop never signals a reused process id."""
    lock = LoopLock(
        version="1.0.0",
        pid=1001,
        started_at=datetime(2026, 12, 9, 9, 0, tzinfo=UTC),
        start_ticks=111,
    )
    loop_lock.write(lock.version, root=tmp_path, pid=lock.pid)  # a present lock
    # the pid's current start marker differs from the record: it was reused
    assert not loop_lock.stop(
        root=tmp_path, lock=lock, pid_exists=lambda _p: True, start_ticks=lambda _p: 222
    )
    assert not forms.loop_stop_path(tmp_path).exists()


def test_each_generation_can_stop_the_others_loop_via_the_shared_marker(tmp_path):
    """GEN-R37: generation 2's stop request is seen by generation 1's loop.

    The loop of every generation polls the same shared ``loop-stop`` marker in
    the state folder of DEL-R28, so generation 2's ``dev-org stop`` ends
    generation 1's loop.
    """
    # generation 1's loop wrote the lock (the record of what runs)
    loop_lock.write("1.0.0", root=tmp_path, pid=1001)
    # generation 2 asks the shared state folder to stop it
    marker_written = loop_lock.stop(root=tmp_path, pid_exists=lambda _p: True, start_ticks=lambda _p: None)
    assert marker_written
    assert (tmp_path / "loop-stop").is_file()


def test_clear_removes_the_lock(tmp_path):
    """The lock can be cleared (e.g. on a clean exit), so the next start is free."""
    loop_lock.write("1.0.0", root=tmp_path)
    assert (tmp_path / "loop.lock").is_file()
    loop_lock.clear(tmp_path)
    assert not (tmp_path / "loop.lock").exists()
