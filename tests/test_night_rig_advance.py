"""The night watch fast-forwards the rig to origin/main (t-GH-657).

After #651 merged on 11.12, the rig had fetched origin/main but stayed on the
old commit, so every merged fix needed a human ``git merge --ff-only
origin/main`` before the watch's graceful code-advance restart (#589 /
``loop_code_advanced``) fired. This test proves the watch's ``advance_rig``
closes that gap on a throwaway clone pair: it fetches origin main each pass and
advances the rig when the rig's branch is an ancestor of origin/main (a
fast-forward), and it leaves the rig alone -- logging "rig diverged from main:
operator decides" -- when the rig has commits of its own or a dirty tree.

The functions are sourced from scripts/night-watch.sh (which has no source-call
guard), as the other watch tests do, and driven against real throwaway git
repositories so the fetch/merge actually happen.
"""

from __future__ import annotations

import pathlib
import subprocess
import time

from dev_org.core.board.loop import loop_handover

ROOT = pathlib.Path(__file__).parent.parent

#: The watch script up to (but not including) the health/dispatch body: just the
#: variable defaults and function definitions, so a test can source it and drive
#: ``advance_rig`` in isolation.
WATCH_FUNCS = (
    (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
)


def _git(repo: pathlib.Path, *args: str) -> str:
    """Run one git command in a throwaway repo, returning its stdout."""
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def _commit(repo: pathlib.Path, filename: str, content: str) -> str:
    """Create one commit in a repo, returning its SHA."""
    path = repo / filename
    path.write_text(content, encoding="utf-8")
    _git(repo, "add", filename)
    _git(
        repo, "-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-m", f"test {filename}"
    )
    return _git(repo, "rev-parse", "HEAD")


def _make_origin(tmp_path: pathlib.Path) -> pathlib.Path:
    """A throwaway non-bare origin repo with a ``main`` branch (initial commit).

    Non-bare so a test can create the merged fix with a plain commit on top and
    the rig's ``git fetch origin main`` sees it (a bare repo cannot be committed
    into without a working tree to push from).
    """
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-b", "main")
    _git(origin, "config", "user.name", "test")
    _git(origin, "config", "user.email", "test@example.com")
    _git(
        origin,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        "base",
    )
    return origin


def _make_rig(tmp_path: pathlib.Path, origin: pathlib.Path) -> pathlib.Path:
    """A throwaway clone of origin that acts as the rig."""
    rig = tmp_path / "rig"
    _git(rig.parent, "clone", str(origin), str(rig))
    _git(rig, "config", "user.name", "test")
    _git(rig, "config", "user.email", "test@example.com")
    return rig


def _run_advance_rig(
    tmp_path: pathlib.Path,
    rig: pathlib.Path,
    *,
    blocked: bool = False,
    loop_pid: int | None = None,
) -> tuple[str, str]:
    """Source the watch functions and run ``advance_rig`` against the rig.

    Returns (stdout, current rig HEAD). ``log``/``BLOCKED_FILE``/
    ``RIG_DIVERGED_MARKER`` are pointed at the throwaway tmp dir so nothing on
    the machine is touched; the rig's fetch/merge act on the real throwaway
    clone. ``loop_pid`` records a loop the watch started, as ``record_loop_pid``
    does, so the real loop-pid helper decides whether the rig must wait for it.
    """
    log = tmp_path / "night-watch.log"
    blocked_file = tmp_path / "BLOCKED.md"
    diverged_marker = tmp_path / "rig-diverged"
    if blocked:
        blocked_file.write_text("DEV-ORG BLOCKED\n", encoding="utf-8")
    pid_file = tmp_path / "loop-pid"
    if loop_pid is not None:
        pid_file.write_text(f"pid={loop_pid}\nstarted={int(time.time())}\n", encoding="utf-8")
    harness = tmp_path / "advance-harness.sh"
    harness.write_text(
        f"set -u\n{WATCH_FUNCS}\n"
        f'LOG="{log}"\n'
        f'DEV_ORG_HOME="{rig}"\n'
        f'BLOCKED_FILE="{blocked_file}"\n'
        f'RIG_DIVERGED_MARKER="{diverged_marker}"\n'
        f'LOOP_PID_FILE="{pid_file}"\n'
        f'LOOP_RECORDS="{tmp_path / "loops"}"\n'
        f'. "{ROOT / "scripts" / "night-watch-loop-pid.sh"}"\n'
        "advance_rig\n"
        f'cat "$LOG" 2>/dev/null || true\n',
        encoding="utf-8",
    )
    done = subprocess.run(
        ["bash", str(harness)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    head = _git(rig, "rev-parse", "HEAD")
    return done.stdout, head


def test_a_fast_forward_advances_the_rig(tmp_path: pathlib.Path) -> None:
    """AC1: when the rig is an ancestor of origin/main, it is fast-forwarded.

    The merged fix reaches the rig the same pass: the rig HEAD moves onto
    origin/main and the advance is logged as ``rig advanced <old> -> <new>``.
    The existing ``loop_code_advanced`` then restarts the loop gracefully.
    """
    origin = _make_origin(tmp_path)
    rig = _make_rig(tmp_path, origin)
    old = _git(rig, "rev-parse", "HEAD")
    # origin/main advances (a merged fix).
    new = _commit(origin, "feature.txt", "merged fix")
    _git(origin, "update-ref", "refs/heads/main", new)

    stdout, head = _run_advance_rig(tmp_path, rig)

    assert head == new  # the rig moved onto origin/main
    assert head != old  # ... and no longer the old commit
    assert f"rig advanced {old} -> {new}" in stdout  # the advance is logged


def test_a_diverged_rig_is_left_alone_and_logged(tmp_path: pathlib.Path) -> None:
    """AC2: a rig with commits of its own is never reset, rebased or merged.

    A rig whose HEAD is not an ancestor of origin/main has local commits that a
    fast-forward cannot carry; the watch leaves the rig exactly where it is and
    logs "rig diverged from main: operator decides", so the operator decides how
    to reconcile.
    """
    origin = _make_origin(tmp_path)
    rig = _make_rig(tmp_path, origin)
    # The rig makes a commit of its own off the shared base.
    rig_own = _commit(rig, "local.txt", "rig-local")
    # origin/main advances on a diverging line.
    new = _commit(origin, "feature.txt", "merged fix")
    _git(origin, "update-ref", "refs/heads/main", new)

    stdout, head = _run_advance_rig(tmp_path, rig)

    assert head == rig_own  # untouched, onto its own commit
    assert head != new  # never moved onto origin/main
    assert "rig diverged from main: operator decides" in stdout  # logged once
    assert "rig advanced" not in stdout  # nothing was merged


def test_a_dirty_tree_is_left_alone(tmp_path: pathlib.Path) -> None:
    """AC2: a rig with a dirty tree is never advanced.

    A fast-forward must not run on uncommitted work: even though the rig HEAD
    is an ancestor of origin/main, a dirty working tree means the advance would
    move the branch out from under the uncommitted changes, so the watch leaves
    it alone and logs the divergence for the operator.
    """
    origin = _make_origin(tmp_path)
    rig = _make_rig(tmp_path, origin)
    old = _git(rig, "rev-parse", "HEAD")
    new = _commit(origin, "feature.txt", "merged fix")
    _git(origin, "update-ref", "refs/heads/main", new)
    # Dirty the rig's working tree without committing.
    (rig / "dirty.txt").write_text("uncommitted", encoding="utf-8")
    _git(rig, "add", "dirty.txt")  # a tracked change, not a stray file

    stdout, head = _run_advance_rig(tmp_path, rig)

    assert head == old  # the working tree is still on the old commit
    assert head != new  # never advanced
    assert "rig diverged from main: operator decides" in stdout  # logged
    assert "rig advanced" not in stdout


def test_an_untracked_file_does_not_hold_the_rig_back(tmp_path: pathlib.Path) -> None:
    """A stray untracked file never blocks the advance.

    On 14 December a settings backup left in the rig held it on old code for
    half an hour. A fast-forward that does not touch an untracked file is safe,
    and git itself refuses one that would overwrite it.
    """
    origin = _make_origin(tmp_path)
    rig = _make_rig(tmp_path, origin)
    new = _commit(origin, "feature.txt", "merged fix")
    _git(origin, "update-ref", "refs/heads/main", new)
    (rig / "settings.bak").write_text("stray", encoding="utf-8")

    stdout, head = _run_advance_rig(tmp_path, rig)

    assert head == new
    assert "rig advanced" in stdout
    assert (rig / "settings.bak").exists()  # the stray file is kept


def test_the_rig_is_not_advanced_while_blocked(tmp_path: pathlib.Path) -> None:
    """AC3: BLOCKED.md stops the advance.

    While the org is blocked, the watch holds off: no fetch-then-merge moves
    the rig, so a blocked night never silently advances the code under a live
    problem. The advance waits for the blockage to clear.
    """
    origin = _make_origin(tmp_path)
    rig = _make_rig(tmp_path, origin)
    old = _git(rig, "rev-parse", "HEAD")
    new = _commit(origin, "feature.txt", "merged fix")
    _git(origin, "update-ref", "refs/heads/main", new)

    stdout, head = _run_advance_rig(tmp_path, rig, blocked=True)

    assert head == old  # untouched while blocked
    assert head != new
    assert "rig advanced" not in stdout
    assert "rig diverged" not in stdout


def _starting_loop() -> subprocess.Popen[bytes]:
    """A live process whose command line is the loop's, as the watch's pid check reads it."""
    proc = subprocess.Popen(["bash", "-c", 'exec -a "python dev-org work --loop --interval 60" sleep 60'])
    cmdline = pathlib.Path(f"/proc/{proc.pid}/cmdline")
    deadline = time.monotonic() + 5
    while b"--loop" not in cmdline.read_bytes() and time.monotonic() < deadline:
        time.sleep(0.02)
    return proc


def test_the_rig_waits_for_a_loop_still_at_its_start_guard(tmp_path: pathlib.Path) -> None:
    """Issue #5505: the rig stays put until the loop it started has passed its guard.

    On 28.12 the watch fast-forwarded the rig while a fresh loop's start guard
    read it, and the guard refused a loop that was current. The watch now waits,
    logs why once, and advances as soon as the loop's record says it passed.
    """
    origin = _make_origin(tmp_path)
    rig = _make_rig(tmp_path, origin)
    old = _git(rig, "rev-parse", "HEAD")
    new = _commit(origin, "feature.txt", "merged fix")
    loop = _starting_loop()
    try:
        assert loop_handover.claim(tmp_path, pid=loop.pid) is None  # registered, guard not passed

        _run_advance_rig(tmp_path, rig, loop_pid=loop.pid)
        stdout, head = _run_advance_rig(tmp_path, rig, loop_pid=loop.pid)
        assert head == old  # left alone while the loop is starting
        assert stdout.count("rig waits") == 1  # the reason is logged once

        loop_handover.mark_guard_passed(tmp_path, pid=loop.pid)
        stdout, head = _run_advance_rig(tmp_path, rig, loop_pid=loop.pid)
    finally:
        loop.kill()
        loop.wait()
    assert head == new  # advanced once the guard has passed
    assert f"rig advanced {old} -> {new}" in stdout


def test_a_recorded_loop_that_has_ended_does_not_hold_the_rig(tmp_path: pathlib.Path) -> None:
    """A recorded pid with no live loop behind it never makes the rig wait."""
    origin = _make_origin(tmp_path)
    rig = _make_rig(tmp_path, origin)
    new = _commit(origin, "feature.txt", "merged fix")
    loop = _starting_loop()
    loop.kill()
    loop.wait()

    stdout, head = _run_advance_rig(tmp_path, rig, loop_pid=loop.pid)

    assert head == new
    assert "rig waits" not in stdout
