"""The night watch must notice a blockage, not grind silently.

The 2026-12-05/06 night: disk filled, deliveries aborted one after another,
each left local uncommitted work, and every retry refused while the loop
kept "delivering" (`result:1`) — about 790 failures against 60 successes,
with no operator notice until a human reviewed the morning traces. This
test recreates exactly that state and proves the watch's blockage check
writes the clear BLOCKED notice with resume commands; it also proves the
notice clears once the state is healthy again.

The check is a standalone bash script, so the health cron, the night
watch, the morning report, and this test all run the exact same code (no
drift between detection and the operator message).
"""

import json
import os
import pathlib
import re
import subprocess
import time
from datetime import UTC, datetime, timedelta

ROOT = pathlib.Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "night-blockage.sh"


def write_deliveries(path: pathlib.Path, results: list[str]) -> None:
    """Append fake follow-trace deliveries with the given results."""
    with path.open("w", encoding="utf-8") as handle:
        for number, result in enumerate(results, start=1):
            payload = {
                "event_type": "loop.delivered",
                "task_id": f"t-GH-{number}",
                "source": "dev-org-loop-test",
                "occurred_at": f"2026-12-06T00:{number:02d}:00+00:00",
                "payload": {"external_id": str(number), "result": result},
            }
            handle.write(json.dumps(payload) + "\n")


def run_check(tmp_path: pathlib.Path, env_extra: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run the blockage script against throwaway state.

    The subprocess env replaces the whole environment, and the script reads
    its defaults through ``$HOME``, so ``HOME`` is pinned to the tmp dir:
    the check runs against throwaway state and can never touch the real
    rig's ``~/.config``.
    """
    block_file = tmp_path / "BLOCKED.md"
    log_file = tmp_path / "night-watch.log"
    env = {
        **env_extra,
        "HOME": str(tmp_path),
        "BLOCKED_FILE": str(block_file),
        "NIGHT_WATCH_LOG": str(log_file),
        "PATH": "/usr/bin:/bin",
    }
    # A test never relies on the machine's own processes: without this a live
    # delivery session matching the worktrees' issue (from a parallel test or
    # the rig) hid an aborted worktree, so the check wrongly declared healthy
    # and failed only in a parallel shuffled run (t-GH-836).
    env = {"LIVE_ISSUE_TAGS": "", "BLOCKED_DISK_FREE_BYTES": str(1 << 50), **env}  # nor its disk (GH-1381)
    return subprocess.run(
        ["bash", str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def make_aborted_worktree(tmp_path: pathlib.Path) -> pathlib.Path:
    """A delivery worktree with uncommitted work, like an abort leaves.

    The real aborted delivery is a git worktree whose branch has a clean
    head and a dirty working tree (the engine's edits were never committed).
    The blockage check reads it with ``git status --porcelain``, so the
    test must be a real repository — a bare directory with stray files
    would not be detected and the test would silently prove nothing.
    """
    worktrees = tmp_path / "worktrees"
    worktrees.mkdir()
    worktree = worktrees / "devorg-t-GH-7-fix"
    worktree.mkdir()
    subprocess.run(
        ["git", "init", "-q", "-b", "devorg-t-GH-7-fix", str(worktree)],
        check=True,
        capture_output=True,
    )
    baseline = worktree / "base.py"
    baseline.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    subprocess.run(
        [
            "git",
            "-C",
            str(worktree),
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "user.name=Test Runner",
            "add",
            "base.py",
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(worktree),
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "user.name=Test Runner",
            "commit",
            "-q",
            "-m",
            "baseline",
        ],
        check=True,
        capture_output=True,
    )
    # The abort's signature: uncommitted work on a clean-head branch.
    (worktree / "half-done.py").write_text("unfinished edit\n", encoding="utf-8")
    return worktrees


def test_grinding_deliveries_write_a_blocked_notice(tmp_path: pathlib.Path) -> None:
    """Thirty failing deliveries in a row => a BLOCKED notice is written.

    The 2026-12-06 state had ~790 `result:1` deliveries and zero successes
    at the window's tail: the loop was alive, "working", and going nowhere.
    The check must say so in a file a person can read at a glance, with the
    exact resume command.
    """
    trace = tmp_path / "follow.jsonl"
    write_deliveries(trace, ["1"] * 30)  # every delivery failed (result:1)

    result = run_check(tmp_path, {"LOOP_EVENTS": str(trace), "WORKTREES": str(tmp_path / "empty")})

    assert result.returncode == 1  # a blockage was detected
    blocked = tmp_path / "BLOCKED.md"
    assert blocked.exists()
    text = blocked.read_text(encoding="utf-8")
    assert "DEV-ORG BLOCKED" in text
    assert "Grinding" in text or "result:1" in text
    assert "night-rescue.sh" in text  # the resume command is written out


def test_aborted_delivery_branches_write_a_blocked_notice(tmp_path: pathlib.Path) -> None:
    """A local worktree with uncommitted work => BLOCKED, the retry would refuse.

    An aborted delivery leaves the branch dirty even though GitHub knows
    nothing about it, so the loop's own guard refuses the retry forever.
    Exactly 23 such worktrees blocked the 2026-12-06 night.
    """
    worktrees = make_aborted_worktree(tmp_path)
    trace = tmp_path / "follow.jsonl"
    write_deliveries(trace, ["1"])  # one delivery, too few for the grind window

    result = run_check(tmp_path, {"LOOP_EVENTS": str(trace), "WORKTREES": str(worktrees)})

    assert result.returncode == 1
    text = (tmp_path / "BLOCKED.md").read_text(encoding="utf-8")
    assert "Aborted delivery branches" in text
    assert "worktree" in text


def test_a_dirty_worktree_with_a_live_delivery_is_not_a_blockage(tmp_path: pathlib.Path) -> None:
    """A dirty worktree is an *aborted* delivery only when no session holds it.

    The 2026-12-06 afternoon regression: the health cron restarted the loop,
    which began a fresh delivery on GH-383 — its worktree was dirty (normal
    mid-edit work) while a live follow process named the issue. The first
    check counted it as aborted and wrote BLOCKED for normal work. A live
    session's dirty tree must not page the operator.
    """
    worktrees = make_aborted_worktree(tmp_path)
    trace = tmp_path / "follow.jsonl"
    write_deliveries(trace, ["1"])

    # A live delivery's follow process names the issue it is working on.
    # exec -a renames argv[0] so the command line carries the issue tag the
    # blockage check searches for, exactly like dev-org's own follow --watch
    # does when it renders a live session.
    live = subprocess.Popen(
        ["bash", "-c", "exec -a devorg-t-GH-7-follow sleep 60"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        result = run_check(
            tmp_path,
            {"LOOP_EVENTS": str(trace), "WORKTREES": str(worktrees), "LIVE_ISSUE_TAGS": "t-GH-7"},
        )
    finally:
        live.terminate()
        live.wait()

    assert result.returncode == 0  # live work, not a blockage
    assert not (tmp_path / "BLOCKED.md").exists()


def test_a_live_delivery_stops_the_watch_from_killing_a_silent_loop() -> None:
    """A silent loop with a live delivery session is busy, never stuck.

    Dec 2026: deliveries died ~20 min into work — exactly STUCK_AFTER_S —
    because the engine sat in one long model request writing no trace
    events, and the watch killed the loop, taking the active delivery
    session with it. The stuck check must yield when a delivery process
    (a dev-org follow carrying the t-GH tag) is alive, so a long engine
    request gets its full budget instead of a kill. The watch sources the
    same helper the blockage check uses, so a live session is recognised
    in both places.
    """
    live = subprocess.Popen(
        ["bash", "-c", "exec -a dev-org follow --watch 5 --cursor devorg-t-GH-7 sleep 15"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        probe = subprocess.run(
            [
                "bash",
                "-c",
                'pgrep -f "dev-org follow.*--cursor devorg-t-GH-" >/dev/null && echo yes',
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    finally:
        live.terminate()
        live.wait()

    assert probe.stdout.strip() == "yes"
    watch = (SCRIPT.parent / "night-watch.sh").read_text(encoding="utf-8")
    assert "live_delivery_running" in watch  # the guard exists in the watch
    assert "A live delivery session is not a hang" in watch  # and documents the rule


def test_the_watch_never_kills_a_silent_loop_with_a_trace_open_session() -> None:
    """t-GH-529: the watch's kill decision consults the engine's own trace.

    The process pattern is not the whole guard: an engine/ACP session can run
    as a separate process the pgrep pattern misses, and the trace silently
    sitting for a long engine request is exactly the aborted-delivery cause
    (Dec 2026, five BLOCKED episodes). The kill decision must come from the
    engine's recorded session — the loop is busy whenever the trace holds an
    open ``session.started``/``loop.picked`` that no closer has ended. The
    watch wires that decision through ``live_trace_session`` (which calls the
    app core's ``live_engine_session_from_trace``), yields ``wait`` when it is
    open, and logs the reason so a silent night stays explainable.
    """
    watch = (SCRIPT.parent / "night-watch.sh").read_text(encoding="utf-8")
    # The trace is the authoritative signal: the watch calls the app's core.
    assert "live_trace_session" in watch
    assert "live_engine_session_from_trace" in watch
    # A session open in the trace makes the loop busy: wait, never kill.
    assert "wait (live session" in watch
    assert "trace silent >" in watch
    # Both guards sit before the kill: a genuinely hung loop (no session at
    # all) still reaches the kill-and-restart (issue #486).
    assert "restarting" in watch
    assert "no live session" in watch


def test_nearly_full_disk_writes_a_blocked_notice(tmp_path: pathlib.Path) -> None:
    """A nearly full disk is a blockage the loop absorbs silently otherwise.

    The night's root cause: 100% full disk made every delivery abort. The
    check pins the free bytes via the test hook and must say "disk".
    """
    trace = tmp_path / "follow.jsonl"
    write_deliveries(trace, ["1"])
    free_2gb = 2 * 1024 * 1024 * 1024  # 2 GiB left, under the 5 GiB threshold

    result = run_check(
        tmp_path,
        {
            "LOOP_EVENTS": str(trace),
            "WORKTREES": str(tmp_path / "empty"),
            "BLOCKED_DISK_FREE_BYTES": str(free_2gb),
            "BLOCKED_DISK_FREE_GB": "5",
        },
    )

    assert result.returncode == 1
    text = (tmp_path / "BLOCKED.md").read_text(encoding="utf-8")
    assert "Disk is nearly full" in text
    assert "free" in text
    assert "GB" in text


def test_a_healthy_state_clears_a_previous_notice(tmp_path: pathlib.Path) -> None:
    """Once the blockage is gone (disk freed, branches stashed), BLOCKED clears.

    After fixing the cause and stashing the aborted branches, the same check
    that wrote the notice must remove it: one source of truth, no stale
    alert the morning report keeps quoting.
    """
    worktrees = make_aborted_worktree(tmp_path)
    trace = tmp_path / "follow.jsonl"
    write_deliveries(trace, ["1"])
    blocked = tmp_path / "BLOCKED.md"

    # First: blocked state (an aborted worktree), notice written.
    first = run_check(tmp_path, {"LOOP_EVENTS": str(trace), "WORKTREES": str(worktrees)})
    assert first.returncode == 1
    assert blocked.exists()

    # Now the operator stashed the branch; the worktree is clean.
    (worktrees / "devorg-t-GH-7-fix" / "half-done.py").unlink()

    second = run_check(tmp_path, {"LOOP_EVENTS": str(trace), "WORKTREES": str(worktrees)})

    assert second.returncode == 0
    assert not blocked.exists()


def test_a_mixed_outcome_stream_is_not_a_grind(tmp_path: pathlib.Path) -> None:
    """Successes interspersed between failures are normal work, not a blockage.

    The grind check must only fire on a run of *consecutive* failures (the
    Dec night's signature: all failing, zero succeeding), so a live system
    with occasional failures does not page the operator.
    """
    trace = tmp_path / "follow.jsonl"
    mixed = [
        "1",
        "0",
        "1",
        "1",
        "0",
        "1",
        "1",
        "1",
        "0",
        "1",
        "1",
        "0",
        "1",
        "1",
        "1",
        "0",
        "1",
        "1",
        "0",
        "1",
    ]
    write_deliveries(trace, mixed)  # window 20; several successes among them

    result = run_check(
        tmp_path,
        {
            "LOOP_EVENTS": str(trace),
            "WORKTREES": str(tmp_path / "empty"),
            "GRIND_WINDOW": "20",
        },
    )

    assert result.returncode == 0
    assert not (tmp_path / "BLOCKED.md").exists()


def test_the_health_call_reports_a_blockage(tmp_path: pathlib.Path) -> None:
    """The 30-minute health cron must surface the BLOCKED flag in one line.

    The night-watch `--health` path is the operator's regular window into
    the rig; when a blockage is active the one-line answer must carry
    "BLOCKED" so the automation log and the morning report see it.
    """
    trace = tmp_path / "follow.jsonl"
    write_deliveries(trace, ["1"] * 30)
    watch = ROOT / "scripts" / "night-watch.sh"
    env = {
        "HOME": str(tmp_path),
        "BLOCKED_FILE": str(tmp_path / "BLOCKED.md"),
        "NIGHT_WATCH_LOG": str(tmp_path / "night-watch.log"),
        "LOOP_EVENTS": str(trace),
        "DEVORG_WORKTREES_ROOT": str(tmp_path / "empty"),
        "BLOCKED_DISK_FREE_GB": "0",  # never a disk blockage in this scenario
        "BLOCKED_DEV_ORG_HOME": str(ROOT),
        "NIGHT_WATCH_NO_START": "1",  # never start the real loop or merge in a test
        "PATH": "/usr/bin:/bin",
    }
    result = subprocess.run(
        ["bash", str(watch), "--health"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert "BLOCKED" in result.stdout  # the one-liner tells the operator


def test_the_watch_skips_protected_class_prs_from_merging() -> None:
    """The watch never merges (or rebases) a PR that touches protected class.

    Dec 2026: the watch merged a specification PR because the file-level
    protected-class check had disappeared in a rig update. The merge loop
    must skip (and log) any PR whose files match the protected surface —
    dev-org-specification.md, spec/, suite/, generations/ — even when the
    PR is green and CLEAN.
    """
    watch = (SCRIPT.parent / "night-watch.sh").read_text(encoding="utf-8")
    # The file-level check exists and names the protected paths.
    assert "protected_files" in watch
    assert "dev-org-specification" in watch
    assert "spec/" in watch
    assert "suite/" in watch
    assert "generations/" in watch
    assert "protected class" in watch  # the skip is logged, not silent


def run_loop_health(tmp_path: pathlib.Path, *, live_issues: str = "") -> str:
    """Run ``ensure_loop_healthy`` in isolation; return ``started=`` plus captured log.

    The night-watch script has no source-call guard, so its functions are
    sourced up to (but not including) the health/dispatch body (which would
    start the real loop and sleep forever). ``start_loop`` is overridden to
    record whether the restart actually happened, and ``log`` writes to the
    throwaway log, so the test can assert both sides of the restart decision
    without touching the real rig. The liveness probe is stubbed to
    ``live_issues`` (a simulated live-session report) and ``loop_running``
    reports a dead loop, so the decision under test is the watch's own, not
    whatever delivery processes happen to be running on this machine.
    """
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    harness = tmp_path / "health-harness.sh"
    harness.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{tmp_path}/night-watch.log"\n'
        f"NIGHT_WATCH_NO_START=0\n"
        f"# Simulate a dead loop and a fixed liveness report deterministically:\n"
        f"# this machine may hold real loop/delivery processes, which are not\n"
        f"# under test here.\n"
        f"loop_running() {{ return 1; }}\n"
        f'live_delivery_issue() {{ printf "%s\\n" "{live_issues}"; }}\n'
        f"started=0\n"
        f"start_loop() {{ started=1; }}\n"
        f"ensure_loop_healthy\n"
        f'echo "started=$started"\n',
        encoding="utf-8",
    )
    done = subprocess.run(
        ["bash", str(harness)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.stdout.strip()


def test_a_live_delivery_session_makes_the_restart_wait(tmp_path: pathlib.Path) -> None:
    """t-GH-460: a live delivery session holds a restart, never starts over it.

    Dec 2026: 383 and 384 died minutes apart because the watch restarted the
    loop while each delivery was mid-work — the engine session died, the branch
    was left dirty, and the next attempt refused to start over it. When the
    watch would restart the loop, it must first check for a live delivery
    session (a follow/tmux process carrying the ``devorg-t-GH-<n>`` tag); if one
    exists, the restart waits for it instead of killing a working delivery, and
    logs its own event so the morning report can say "restart waited for GH-383".
    """
    result = run_loop_health(tmp_path, live_issues="GH-383")

    assert result == "started=0"  # the restart waited; no fresh loop was started
    log_text = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "restart waited for GH-383" in log_text  # the wait is logged by issue


def test_no_live_session_restarts_as_today(tmp_path: pathlib.Path) -> None:
    """t-GH-460: a genuinely dead loop with no live session still restarts.

    The wait must never stop a healthy restart: when no delivery session is
    live, the watch starts a fresh loop exactly as before. Only a live
    delivery's session processes hold the restart.
    """
    result = run_loop_health(tmp_path, live_issues="")

    assert result == "started=1"  # no live session: restart as today
    log_file = tmp_path / "night-watch.log"
    log_text = log_file.read_text(encoding="utf-8", errors="ignore") if log_file.exists() else ""
    assert "restart waited for" not in log_text


def test_live_delivery_issue_detects_the_session_process() -> None:
    """t-GH-460: the liveness probe finds a delivery session by its process tag.

    The wait is driven by the real process signal, so the probe genuinely
    recognises a delivery's follow process (carrying the ``devorg-t-GH-<n>``
    tag), not just the stubbed report. A fake live session must name its issue;
    whether any real delivery is also running here is beside the point.
    """
    live = subprocess.Popen(
        ["bash", "-c", 'exec -a "dev-org follow --watch 5 --cursor devorg-t-GH-777" sleep 15'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        probe = subprocess.run(
            [
                "bash",
                "-c",
                (
                    '{ pgrep -af "dev-org follow.*--cursor devorg-t-GH-" 2>/dev/null; '
                    '  pgrep -af "DEV-ORG t-GH-[0-9]" 2>/dev/null; } | grep -o "GH-[0-9]*" | sort -u'
                ),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    finally:
        live.terminate()
        live.wait()

    assert "GH-777" in probe.stdout.split()  # the fake session is seen by the probe


# ---------------------------------------------------------------------------
# t-GH-580: the rescue command a blockage names reconciles before a fresh start
# ---------------------------------------------------------------------------


def run_rescue(tmp_path: pathlib.Path, *, healthy: bool) -> subprocess.CompletedProcess[str]:
    """Run scripts/night-rescue.sh against throwaway state."""
    rescue = ROOT / "scripts" / "night-rescue.sh"
    env = {
        "HOME": str(tmp_path),
        "BLOCKED_FILE": str(tmp_path / "BLOCKED.md"),
        "NIGHT_WATCH_LOG": str(tmp_path / "night-watch.log"),
        "STOP_MARKER": str(tmp_path / "loop-stop"),
        "RESCUE_DEV_ORG_HOME": str(ROOT),
        "WORKTREES": str(tmp_path / "empty"),
        "LOOP_EVENTS": str(tmp_path / "follow.jsonl"),
        "BLOCKED_DISK_FREE_GB": "0",  # never a disk blockage here
        "PATH": "/usr/bin:/bin",
        # Dry run: the rescue lists the machine's real watch processes, so
        # without this a test run retired the operator's live watch.
        "NIGHT_KILL": "0",
        # A test never relies on the machine's own processes: a live delivery
        # session matching t-GH-7 (from a parallel test or the rig) hid the
        # aborted worktree and made the rescue clear a kept notice (t-GH-836).
        "LIVE_ISSUE_TAGS": "",
    }
    if not healthy:
        # A still-blocked state (an aborted worktree) the check keeps noticing.
        worktrees = make_aborted_worktree(tmp_path)
        env["WORKTREES"] = str(worktrees)
    return subprocess.run(
        ["bash", str(rescue)], env=env, capture_output=True, text=True, timeout=60, check=False
    )


def test_the_rescue_consumes_a_stale_stop_marker_without_touching_the_loop(tmp_path) -> None:
    """The rescue reconciles a stale stop-marker; it never kills or starts a loop.

    A `dev-org interrupt` that killed an old loop but was never consumed leaves
    a stop-marker that stops a fresh loop at its first boundary. The rescue
    consumes it (like the loop itself consumes an honored stop) before a fresh
    start, and never starts or kills a loop of its own — starting the watch is
    the operator's next step, as the blocked notice already shows.
    """
    stop = tmp_path / "loop-stop"
    stop.write_text("requested\n", encoding="utf-8")
    result = run_rescue(tmp_path, healthy=True)

    assert result.returncode == 0
    assert not stop.exists()  # the stale stop-marker was consumed
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "consumed a stale loop stop-marker" in log  # the reconcile is logged


def test_the_rescue_keeps_the_blocked_notice_while_the_state_is_still_broken(tmp_path) -> None:
    """The rescue does not clear a notice the night's own check still finds justified.

    The BLOCKED notice is the authoritative state; the rescue clears it only
    through the blockage check the watch itself runs, so an operator who has
    not yet fixed the cause is not told the rig is resume-ready. Here the
    state is still blocked (an aborted worktree), so the notice stays.
    """
    blocked = tmp_path / "BLOCKED.md"
    blocked.write_text("DEV-ORG BLOCKED\n", encoding="utf-8")
    run_rescue(tmp_path, healthy=False)

    assert blocked.exists()  # the notice was kept while the state is broken
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "blockage notice kept" in log


def test_the_rescue_clears_the_notice_once_the_state_is_healthy(tmp_path) -> None:
    """After the operator fixes the cause, the same check clears the notice."""
    blocked = tmp_path / "BLOCKED.md"
    blocked.write_text("DEV-ORG BLOCKED\n", encoding="utf-8")
    result = run_rescue(tmp_path, healthy=True)

    assert result.returncode == 0
    assert not blocked.exists()  # healthy state: no stale alert the morning quotes
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "blockage notice cleared" in log


# ---------------------------------------------------------------------------
# t-GH-598: the watch resolves a CHANGELOG-only rebase conflict itself
# ---------------------------------------------------------------------------
# A CHANGELOG conflict is an append-merge, not a real conflict: every delivery
# appends its entry, so a rebase that pulls main in yields two streams of new
# entries under "Unreleased" that can both be kept. The watch rebases each PR
# in a throwaway clone with a CHANGELOG-aware union driver scoped to that clone
# (scripts/night-changelog-merge.sh); a conflict that touches only CHANGELOG.md
# resolves itself and the rebase continues. These tests drive the watch's own
# `rebase_branch` against a throwaway local origin (REBASE_ORIGIN) so the exact
# rebase runs without touching the live GitHub remote.

GIT_IDENTITY = ["-c", "user.email=test@example.invalid", "-c", "user.name=Test Runner"]


def git(repo: pathlib.Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run git in a repo/working dir against throwaway state."""
    return subprocess.run(
        ["git", *GIT_IDENTITY, "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=check,
    )


def changelog_head(base_entry: str = "base entry") -> str:
    """A plausible CHANGELOG.md head with one entry under Unreleased."""
    return f"# Changelog\n\n## Unreleased\n\n### Added\n- {base_entry}\n"


def changelog_added(entries: list[str], base_entry: str = "base entry") -> str:
    """A CHANGELOG.md with the given new entries inserted before the base entry."""
    bullets = "".join(f"- {e}\n" for e in entries)
    return "# Changelog\n\n## Unreleased\n\n### Added\n" + bullets + f"- {base_entry}\n"


def make_rebase_origin(
    tmp_path: pathlib.Path,
    *,
    branch_entries: list[str],
    main_entries: list[str],
    branch_side_file: str = "",
    main_side_file: str = "",
) -> pathlib.Path:
    """A local origin with main and one delivery branch that both edited CHANGELOG.

    Both sides add their entries under the same "### Added" list, which is a
    genuine CHANGELOG conflict (Dec 2026: #581, #592). An optional second file
    can be edited on both sides to make the rebase conflict on a *different*
    file too — the case that must stay a documented blockage.
    """
    work = tmp_path / "repo"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    (work / "CHANGELOG.md").write_text(changelog_head(), encoding="utf-8")
    (work / "code.py").write_text("base code\n", encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "base")

    origin = tmp_path / "origin.git"
    git(work, "clone", "--bare", str(work), str(origin))
    git(work, "remote", "add", "origin", str(origin))
    git(work, "push", "-q", "origin", "main")

    # The delivery branch adds its CHANGELOG entry (and optional other-file edit).
    git(work, "checkout", "-q", "-b", "devorg-t-GH-598-fix")
    (work / "CHANGELOG.md").write_text(changelog_added(branch_entries), encoding="utf-8")
    if branch_side_file:
        (work / "code.py").write_text(branch_side_file, encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "branch entry")
    git(work, "push", "-q", "origin", "devorg-t-GH-598-fix")

    # Main advances with its own CHANGELOG entry (and optional other-file edit),
    # so a rebase of the branch onto main hits a genuine conflict.
    git(work, "checkout", "-q", "main")
    (work / "CHANGELOG.md").write_text(changelog_added(main_entries), encoding="utf-8")
    if main_side_file:
        (work / "code.py").write_text(main_side_file, encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "main entry")
    git(work, "push", "-q", "origin", "main")
    return origin


def run_rebase(
    tmp_path: pathlib.Path,
    origin: pathlib.Path,
) -> subprocess.CompletedProcess[str]:
    """Run the watch's own ``rebase_branch`` against a throwaway local origin.

    The watch functions are sourced up to (but not including) the health/
    dispatch body, which would start the real loop. ``REBASE_ORIGIN`` and
    ``WORKTREE_BASE`` point at throwaway state, and ``SCRIPT_DIR`` is pinned to
    this repo's scripts dir so the CHANGELOG union driver resolves; the rebase
    runs the exact code the night watch runs, against a real local git origin.
    """
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    harness = tmp_path / "rebase-harness.sh"
    harness.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{tmp_path}/night-watch.log"\n'
        f'WORKTREE_BASE="{tmp_path}/worktrees"\n'
        f'REBASE_ORIGIN="{origin}"\n'
        f'SCRIPT_DIR="{ROOT / "scripts"}"\n'
        f'rebase_branch "devorg-t-GH-598-fix" "" "598"; rc=$?\n'
        f'echo "rc=$rc"\n'
        f"exit $rc\n",
        encoding="utf-8",
    )
    (tmp_path / "worktrees").mkdir(exist_ok=True)
    env = dict(os.environ)
    env.setdefault("GIT_AUTHOR_NAME", "Test Runner")
    env.setdefault("GIT_AUTHOR_EMAIL", "test@example.invalid")
    env.setdefault("GIT_COMMITTER_NAME", "Test Runner")
    env.setdefault("GIT_COMMITTER_EMAIL", "test@example.invalid")
    return subprocess.run(
        ["bash", str(harness)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
    )


_REBASED_CHECK_COUNTER = [0]


def rebased_changelog(origin: pathlib.Path, tmp_path: pathlib.Path) -> str:
    """The CHANGELOG on the rebased delivery branch at the origin."""
    check = tmp_path / f"rebased-check-{_REBASED_CHECK_COUNTER[0]}"
    _REBASED_CHECK_COUNTER[0] += 1
    git(origin, "clone", str(origin), str(check))
    git(check, "checkout", "-q", "devorg-t-GH-598-fix")
    return (check / "CHANGELOG.md").read_text(encoding="utf-8")


def _branch_ahead_of_origin_main(checkout: pathlib.Path) -> bool:
    """True when the rebased branch is ahead of main => the PR is CLEAN."""
    git(checkout, "fetch", "-q", "origin")
    git(checkout, "merge-base", "--is-ancestor", "origin/main", "origin/devorg-t-GH-598-fix")


def test_rebase_resolves_a_changelog_only_conflict(tmp_path: pathlib.Path) -> None:
    """t-GH-598 AC1: a CHANGELOG-only conflict resolves, the rebase continues, PR CLEAN.

    Both sides append to the same "### Added" list. The watch's union driver
    keeps both entries, the rebase pushes the branch, and the PR becomes CLEAN
    (the rebased branch is ahead of main) — no hand merge, no blockage.
    """
    origin = make_rebase_origin(
        tmp_path,
        branch_entries=["branch entry"],
        main_entries=["main entry"],
    )
    result = run_rebase(tmp_path, origin)

    assert result.returncode == 0  # the rebase continued and pushed
    changelog = rebased_changelog(origin, tmp_path)
    assert "- main entry" in changelog  # the other side's entry was kept
    assert "- branch entry" in changelog  # the rebased side's entry was kept
    assert changelog.count("- main entry") == 1
    assert changelog.count("- branch entry") == 1
    assert "<<<<<<<" not in changelog  # no conflict residue
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "merged CHANGELOG for PR #598" in log  # AC3: the resolution is logged
    _branch_ahead_of_origin_main(tmp_path / "repo")  # the PR is CLEAN


def test_rebase_leaves_a_conflict_on_another_file_as_a_blockage(tmp_path: pathlib.Path) -> None:
    """t-GH-598 AC1: a conflict on any other file stays a documented blockage.

    Even though CHANGELOG.md resolves itself, a second file that conflicts on
    both sides still fails the rebase, so the PR keeps its quiet window and is
    never auto-pushed over a real conflict.
    """
    origin = make_rebase_origin(
        tmp_path,
        branch_entries=["branch entry"],
        main_entries=["main entry"],
        branch_side_file="branch code v2\n",
        main_side_file="main code v2\n",
    )
    result = run_rebase(tmp_path, origin)

    assert result.returncode != 0  # code.py conflict => the rebase still fails
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "merged CHANGELOG for PR #598" not in log  # no false auto-resolution claim


def test_changelog_union_is_idempotent_across_two_rebases(tmp_path: pathlib.Path) -> None:
    """t-GH-598 AC2: rebasing twice produces the same CHANGELOG; nothing lost or duped.

    After the first union the branch carries both sides' entries. Main then
    advances with another entry; the second rebase re-unions without losing the
    earlier merge and without duplicating any entry.
    """
    origin = make_rebase_origin(
        tmp_path,
        branch_entries=["branch entry"],
        main_entries=["main entry"],
    )
    first = run_rebase(tmp_path, origin)
    assert first.returncode == 0
    after_first = rebased_changelog(origin, tmp_path)

    # Main advances again with one more entry; rebase the same branch once more.
    work = tmp_path / "repo"
    git(work, "checkout", "-q", "main")
    (work / "CHANGELOG.md").write_text(
        changelog_added(["main entry", "main entry two"]),
        encoding="utf-8",
    )
    git(work, "add", "CHANGELOG.md")
    git(work, "commit", "-q", "-m", "main entry two")
    git(work, "push", "-q", "origin", "main")

    second = run_rebase(tmp_path, origin)
    assert second.returncode == 0
    after_second = rebased_changelog(origin, tmp_path)

    # Both entries already merged survive; the new entry is added; none duped.
    lines = after_second.splitlines()
    for entry in ("- main entry", "- main entry two", "- branch entry", "- base entry"):
        assert lines.count(entry) == 1
    # No conflict residue, and nothing from the first merge was lost in the second.
    assert "<<<<<<<" not in after_second
    for line in after_first.splitlines():
        assert line in after_second
    _branch_ahead_of_origin_main(work)  # the PR stays CLEAN across rebases


def test_changelog_resolution_is_scoped_to_the_watchs_throwaway_clone() -> None:
    """t-GH-598 AC3: the union resolves only inside the watch's rebase clone.

    The merge driver and .gitattributes must be configured in the throwaway
    clone alone, never globally: a manual rebase outside the watch, or a
    protected-class PR (which the merge pass skips entirely), is never
    silently union-merged. This asserts the scoping in the script — the
    driver lives in its own file and the watch points git at it only with a
    clone-local `git -C "$work" config` plus an untracked .gitattributes.
    """
    watch = (SCRIPT.parent / "night-watch.sh").read_text(encoding="utf-8")
    driver = (SCRIPT.parent / "night-changelog-merge.sh").read_text(encoding="utf-8")
    # The driver is its own file: rebasing without the watch cannot run it.
    assert "night-changelog-merge.sh" in watch
    assert "merge=changelog-union" in watch  # wired through .gitattributes
    # It is scoped to the throwaway clone (clone-local config), not a global
    # merge driver a manual rebase or another script would pick up.
    assert 'git -C "$work" config merge.changelog-union.driver' in watch
    # And it only ever handles CHANGELOG.md, never protected-class paths.
    assert "CHANGELOG.md merge=changelog-union" in watch
    assert "protected-class" in driver  # the doc comment says it never applies there


# t-GH-597: the code-advance restart is bounded — a refusing loop is killed
# after the wait, never waited on forever
# ---------------------------------------------------------------------------


def run_code_advance_restart(  # noqa: PLR0913 - a hand-picked decision surface
    tmp_path: pathlib.Path,
    *,
    requested: str,
    asked_at: int,
    now: int,
    live_session: str = "",
    live_delivery: bool = False,
) -> tuple[str, str]:
    """Drive ``loop_code_advanced`` in isolation against a crafted state file.

    The night-watch script has no source-call guard, so its functions are
    sourced up to (but not including) the health/dispatch body. ``now_s`` is
    pinned to ``now`` so the bound is exercised without waiting it out in
    real time; ``live_trace_session``/``live_delivery_running`` report the
    caller's liveness (never whatever processes happen to run on this
    machine); and ``kill_loop_processes``/``start_loop_without_stepping_on_live_delivery``
    are stubbed to echo ``kill``/``start`` so the decision can be observed
    without touching the real loop. Returns the harness stdout and stderr.
    """
    state = tmp_path / "loop-code-state"
    lines = ["started=oldcode"]
    if requested:
        lines.append(f"requested={requested}")
    if asked_at:
        lines.append(f"asked_at={asked_at}")
    state.write_text("\n".join(lines) + "\n", encoding="utf-8")

    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    harness = tmp_path / "code-advance-harness.sh"
    harness.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{tmp_path}/night-watch.log"\n'
        f"LOOP_CODE_STATE={state}\n"
        f"DEV_ORG_HOME={ROOT}\n"  # a real git repo, so the HEAD read yields a code
        f"now_s() {{ echo {now}; }}\n"
        f"live_trace_session() {{ printf '%s\\n' '{live_session}'; }}\n"
        f"live_delivery_running() {{ {'true' if live_delivery else 'false'}; }}\n"
        f"kill_loop_processes() {{ echo 'KILL'; }}\n"
        f"start_loop_without_stepping_on_live_delivery() {{ echo 'START'; }}\n"
        f"if loop_code_advanced; then echo HANDLED; else echo WAITED; fi\n"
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
    return done.stdout, done.stderr


def test_a_refusing_loop_past_the_bound_is_killed_and_replaced(tmp_path: pathlib.Path) -> None:
    """AC1: a loop that refuses the graceful stop is killed after the bound.

    Red on the old code (a pending ``requested=`` made ``loop_code_advanced``
    wait forever — the Dec 09/10 loop sat in stale_checkout refusal, the
    interrupt did not end it, and the requested marker blocked the restart for
    two hours). Green on the new: a restart requested more than
    RESTART_WAIT_BOUND_S ago, with no live session and no live delivery, is
    forced — the loop's own processes are killed and a fresh one started, the
    kill and its reason logged.
    """
    asked_at = 1_000_000
    past_bound = asked_at + 1200 + 10  # 1210 s after the request, past the 1200 s bound
    stdout, _ = run_code_advance_restart(
        tmp_path,
        requested="newcode",
        asked_at=asked_at,
        now=past_bound,
    )

    lines = stdout.splitlines()
    assert "HANDLED" in lines  # the refusing loop no longer blocks the restart forever
    assert "KILL" in lines  # the loop's own processes were killed
    assert "START" in lines  # a fresh loop was started on the new code
    assert any("killing and starting fresh" in line for line in lines)  # the kill is logged


def test_within_the_bound_the_restart_keeps_waiting(tmp_path: pathlib.Path) -> None:
    """The bound is what limits the wait: within it, the loop is left alone.

    A fresh request that has waited only a little time must not be forced
    early — the loop is given its full bound to honour the graceful interrupt
    at a boundary before any kill is considered.
    """
    asked_at = 1_000_000
    well_within = asked_at + 60  # a minute in, far short of the 1200 s bound
    stdout, _ = run_code_advance_restart(tmp_path, requested="newcode", asked_at=asked_at, now=well_within)

    lines = stdout.splitlines()
    assert "WAITED" in lines  # still waiting: the interrupt may yet be honoured
    assert "KILL" not in lines  # nothing was killed
    assert "START" not in lines  # nothing was started


def test_a_live_engine_session_extends_the_wait_past_the_bound(tmp_path: pathlib.Path) -> None:
    """AC2: a live engine session always extends the wait; the kill skips it.

    The kill never touches a delivery that is mid-work. Even well past the
    bound, a loop whose trace records a live engine session is busy and must
    not be taken down — the wait continues and the reason is logged, never a
    kill (the Dec 09/10 restart must not abort an active delivery).
    """
    asked_at = 1_000_000
    far_past = asked_at + 1200 + 10_000  # hours past the bound
    stdout, _ = run_code_advance_restart(
        tmp_path,
        requested="newcode",
        asked_at=asked_at,
        now=far_past,
        live_session="GH-7",
    )

    lines = stdout.splitlines()
    assert "WAITED" in lines  # the live session holds the wait
    assert "KILL" not in lines  # no kill while a session is live
    assert "START" not in lines  # no restart over a live delivery
    assert any("still waiting" in line and "GH-7" in line for line in lines)  # the reason names the session


def test_a_live_delivery_process_extends_the_wait_past_the_bound(tmp_path: pathlib.Path) -> None:
    """A live delivery process is as loud as a trace session: still no kill.

    The process guard is the second net behind the trace (issue #529): a
    delivery process carrying the issue tag means the loop is mid-work, so a
    restart past the bound waits for it rather than killing it.
    """
    asked_at = 1_000_000
    far_past = asked_at + 1200 + 10_000
    stdout, _ = run_code_advance_restart(
        tmp_path,
        requested="newcode",
        asked_at=asked_at,
        now=far_past,
        live_delivery=True,
    )

    lines = stdout.splitlines()
    assert "WAITED" in lines
    assert "KILL" not in lines
    assert "START" not in lines


def test_ensure_loop_healthy_forces_the_refusing_restart_past_the_bound(tmp_path: pathlib.Path) -> None:
    """The bound is wired through the watch's round, not just one helper.

    ``ensure_loop_healthy`` is what every round calls; it must reach the
    code-advance overdue decision and force the refusing restart. A pending
    ``requested=`` past the bound, on a running loop with no live session,
    is killed and a fresh loop started from the round itself.
    """
    state = tmp_path / "loop-code-state"
    asked_at = 1_000_000
    state.write_text(f"started=oldcode\nrequested=newcode\nasked_at={asked_at}\n", encoding="utf-8")
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    harness = tmp_path / "wheel-harness.sh"
    harness.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{tmp_path}/night-watch.log"\n'
        f"LOOP_CODE_STATE={state}\n"
        f"DEV_ORG_HOME={ROOT}\n"  # a real git repo, so the HEAD read yields a code
        f"now_s() {{ echo {asked_at + 1200 + 10}; }}\n"
        f"live_trace_session() {{ printf '%s\\n' ''; }}\n"
        f"live_delivery_running() {{ false; }}\n"
        f"kill_loop_processes() {{ echo 'KILL'; }}\n"
        f"start_loop_without_stepping_on_live_delivery() {{ echo 'START'; }}\n"
        f"loop_running() {{ return 0; }}\n"  # a loop is alive: the code-advance path runs
        f"ensure_loop_healthy\n"
        f'echo "round-rc=$?"\n'
        f'cat "$LOG" 2>/dev/null || true\n',
        encoding="utf-8",
    )
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True, timeout=60, check=False)

    lines = done.stdout.splitlines()
    assert "KILL" in lines  # the refusing loop was killed by the round
    assert "START" in lines  # and a fresh loop launched
    assert any("killing and starting fresh" in line for line in lines)  # the reason was logged


# ---------------------------------------------------------------------------
# t-GH-601: the watch dedupes its generations; one cycler, no do_wait parents
# ---------------------------------------------------------------------------


def run_watch_dedupe(
    tmp_path: pathlib.Path, *, watch_pid: int, live_pids: list[int]
) -> subprocess.CompletedProcess[str]:
    """Run the watch's ``dedupe_watch`` in isolation from one generation's view.

    The night-watch script has no source-call guard, so its preamble is sourced
    up to (but not including) the health/dispatch body. ``live_watch_pids`` is
    stubbed to the fake generation set and ``kill`` is a recorder, so a test can
    prove, for a given point of view (``watch_pid``), which generations are
    retired and which survives, without ever signalling a real process. When the
    generation is not the cycler, ``dedupe_watch`` ``exit``s, so the "KEPT"
    marker is only printed when the cycler survives the call.
    """
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    harness = tmp_path / "dedupe-harness.sh"
    harness.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{tmp_path}/night-watch.log"\n'
        f"WATCH_PID={watch_pid}\n"
        f"live_watch_pids() {{ printf '%s\\n' {' '.join(str(p) for p in live_pids)}; }}\n"
        f'killed=""\n'
        f'kill() {{ killed="$killed $1"; }}\n'
        f"dedupe_watch\n"
        f'echo "KEPT killed=$killed"\n',
        encoding="utf-8",
    )
    return subprocess.run(
        ["bash", str(harness)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_three_watch_generations_collapse_to_one_cycler(tmp_path: pathlib.Path) -> None:
    """t-GH-601: the cycler (newest generation) lives; the older generations retire.

    The Dec 2026 night ran two to three watch processes at once because older
    generations sat as do_wait parents holding the loop. From the cycler's own
    point of view (the youngest, pid 2002) ``dedupe_watch`` retires the other two
    and survives to run the cycle. Only bare watch pids are targeted — the loop is
    a separate process and is never named.
    """
    result = run_watch_dedupe(tmp_path, watch_pid=2002, live_pids=[2000, 2001, 2002])

    assert "KEPT" in result.stdout  # the cycler survives the dedup
    assert "killed= 2000 2001" in result.stdout  # the do_wait parents are retired
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "retired duplicate watch generation pid 2000" in log
    assert "retired duplicate watch generation pid 2001" in log
    assert "pid 2002" not in log  # the cycler is never itself retired


def test_a_do_wait_parent_generation_retires_itself(tmp_path: pathlib.Path) -> None:
    """t-GH-601: a generation that is not the cycler recognises it is retired.

    The do_wait parent (an older generation, pid 2000) that only holds the loop
    while a newer cycler runs the cycle must exit cleanly on its own, never
    killing anything else (the loop in particular). ``dedupe_watch`` ``exit``s, so
    the KEPT marker is absent and the log names the surviving cycler.
    """
    result = run_watch_dedupe(tmp_path, watch_pid=2000, live_pids=[2000, 2001, 2002])

    assert "KEPT" not in result.stdout  # it retired instead of surviving
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "not the cycler (cycler is pid 2002)" in log
    assert "retiring this duplicate generation" in log


def test_a_fresh_watch_takes_over_from_one_older_do_wait_generation(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-744 AC1: with one older do_wait generation alive, the fresh watch becomes cycler.

    The youngest generation (pid 2002) and a single older do_wait parent (pid
    2000) both run; the younger must win the election and retire the older one
    rather than retire itself. Before issue #744 the candidate set skipped this
    process, so the older parent won and no watch ever ran the cycle.
    """
    result = run_watch_dedupe(tmp_path, watch_pid=2002, live_pids=[2000, 2002])

    assert "KEPT" in result.stdout  # the fresh watch survives as the cycler
    assert "killed= 2000" in result.stdout  # the do_wait parent is retired
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "retired duplicate watch generation pid 2000" in log
    assert "not the cycler" not in log  # the youngest never retires itself


def test_an_older_do_wait_generation_retires_itself_to_a_fresh_watch(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-744: the older do_wait parent recognises a newer cycler and retires itself.

    From the older parent's own point of view (pid 2000), the fresh watch (pid
    2002) is the cycler; the parent must exit cleanly on its own, never killing
    the fresh watch or the loop.
    """
    result = run_watch_dedupe(tmp_path, watch_pid=2000, live_pids=[2000, 2002])

    assert "KEPT" not in result.stdout  # the older parent retires instead
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "not the cycler (cycler is pid 2002)" in log
    assert "retiring this duplicate generation" in log


def test_dedup_runs_in_the_cycle_before_the_merge_and_loop_checks() -> None:
    """t-GH-601 AC3: only the cycler reaches the merge pass and the loop check.

    The dedup opens every cycle and the script's startup, and the merge pass runs
    only after it, so a restarted watch is never a second processor of a PR. With
    t-GH-462 the watch no longer merges — the loop owns the merge pass — so the
    step the dedup must precede in the cycle is the watch's heartbeat keep-alive
    (``merge_owned_by_loop``), which refreshes the merge-pass heartbeat for the
    health screen; ``merge_green_prs`` no longer exists here. The regression
    probes the ordering in the main loop: ``dedupe_watch`` precedes
    ``ensure_loop_healthy`` and ``merge_owned_by_loop``, and appears once at
    startup before the loop.
    """
    watch = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8")
    loop = watch.split("while true; do", 1)[1].split("\ndone", 1)[0]
    assert "dedupe_watch" in loop
    assert loop.index("dedupe_watch") < loop.index("ensure_loop_healthy")
    assert loop.index("dedupe_watch") < loop.index("merge_owned_by_loop")
    # Startup dedup also runs before the cycle begins.
    startup = watch.split("--health", 1)[1] if "--health" in watch else watch
    assert "dedupe_watch" in startup


def run_rescue_one_watch(
    tmp_path: pathlib.Path, *, pids: list[int], kill: bool
) -> subprocess.CompletedProcess[str]:
    """Run the rescue's one-watch rule with a fake generation set, recording its log."""
    env = {
        "HOME": str(tmp_path),
        "BLOCKED_FILE": str(tmp_path / "BLOCKED.md"),
        "NIGHT_WATCH_LOG": str(tmp_path / "night-watch.log"),
        "STOP_MARKER": str(tmp_path / "loop-stop"),
        "RESCUE_DEV_ORG_HOME": str(ROOT),
        "WORKTREES": str(tmp_path / "empty"),
        "LOOP_EVENTS": str(tmp_path / "follow.jsonl"),
        "BLOCKED_DISK_FREE_GB": "0",
        "TEST_WATCH_PIDS": " ".join(str(p) for p in pids),
        "NIGHT_KILL": "1" if kill else "0",
        "PATH": "/usr/bin:/bin",
    }
    return subprocess.run(
        ["bash", str(ROOT / "scripts" / "night-rescue.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_the_rescue_keeps_one_cycler_and_retires_do_wait_parents(tmp_path: pathlib.Path) -> None:
    """t-GH-601 AC2: three generations become one cycler; the loop is untouched.

    The rescue's one-watch rule keeps the youngest generation (the cycler that
    owns the cycle, pid 2002) and retires the older do_wait parents, without ever
    touching the delivery loop. The regression proves the *selection* is the
    cycler rather than the oldest — the do_wait parent the rescue previously
    would have kept.
    """
    result = run_rescue_one_watch(tmp_path, pids=[2000, 2001, 2002], kill=False)

    assert result.returncode == 0
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "keeping the cycler pid 2002" in log  # the newest owns the cycle
    assert "would retire duplicate watch generation pid 2000" in log
    assert "would retire duplicate watch generation pid 2001" in log
    # Nothing that would touch the delivery loop: only bare watch pids are named.
    assert "work --loop" not in log


def test_the_rescue_one_watch_rule_signals_only_watch_generations(tmp_path: pathlib.Path) -> None:
    """t-GH-601 AC2/AC3: with real signalling, only the older watch generations die.

    With NIGHT_KILL on, the rescue actually retires the two do_wait parents and
    leaves the cycler alive. The pids are high, non-existent numbers, so nothing
    real is harmed, but the log proves the kill path excludes the cycler and never
    names the loop.
    """
    result = run_rescue_one_watch(tmp_path, pids=[1000000, 1000001, 1000002], kill=True)

    assert result.returncode == 0
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert "keeping the cycler pid 1000002" in log
    assert "retired duplicate watch generation pid 1000000" in log
    assert "retired duplicate watch generation pid 1000001" in log
    assert "1000002 retired" not in log  # the cycler is never retired
    assert "work --loop" not in log  # the loop is never a kill target


def test_the_rescue_and_the_watch_share_the_same_cycler_rule() -> None:
    """t-GH-601: watch and rescue elect the same cycler, so the two cannot drift.

    The mandate asks both scripts to keep the same invariant. Both define the
    identical ``select_cycler``: the highest pid (newest generation) wins, for the
    same fake generation set. This pins the shared invariant in one test.
    """
    watch = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8")
    rescue = (ROOT / "scripts" / "night-rescue.sh").read_text(encoding="utf-8")
    # The election rule is byte-identical in both scripts.
    rule = "printf '%s\\n' \"$@\" | sort -n | tail -1"
    assert rule in watch
    assert rule in rescue
    # And both gather generations from the identical bare-watch pattern, so a
    # ``--health`` cron call is never counted as a generation in either.
    # The pattern anchors at the start and matches both the relative and an
    # absolute script path (`^bash [^ ]*scripts/night-watch.sh$`): it must
    # never match a `bash -c` wrapper that merely launches the watch.
    assert r'NIGHT_WATCH_PATTERN="${NIGHT_WATCH_PATTERN:-^bash [^ ]*scripts/night-watch\.sh$}"' in watch
    assert r'NIGHT_WATCH_PATTERN="${NIGHT_WATCH_PATTERN:-^bash [^ ]*scripts/night-watch\.sh$}"' in rescue


def test_a_replaced_script_file_reexecs_rather_than_read_on(tmp_path: pathlib.Path) -> None:
    """t-GH-601 AC4: a watch whose script file is replaced on disk re-execs itself.

    bash reads a script line-by-line; a rig sync that replaces night-watch.sh
    under a running watch would otherwise make a live watch start reading the new
    file's body mid-cycle (2026-12-10: a watch alive since 10:18 read a replaced
    night-watch.sh and stopped starting loops). ``re_exec_if_replaced`` detects
    the inode change and ``exec``s a fresh copy from disk, so a running watch
    never keeps reading a changed file line-by-line.
    """
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    fake = tmp_path / "fake-watch.sh"
    fake.write_text('echo "OLD"\n', encoding="utf-8")
    old_inode = fake.stat().st_ino
    # Rewrite the file through a fresh inode (rename a sibling over it), like a
    # rig sync that replaces the file rather than editing it in place: the path
    # then points at a new file with a new inode, which the running bash has not
    # opened.
    fake_new = tmp_path / "fake-watch.sh.new"
    fake_new.write_text('echo "REEXEC_OK"\n', encoding="utf-8")
    fake_new.replace(fake)

    log_file = tmp_path / "r.log"
    harness = tmp_path / "reexec-harness.sh"
    harness.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{log_file}"\n'
        f'WATCH_SCRIPT_PATH="{fake}"\n'
        f"WATCH_FILE_INODE={old_inode}\n"
        f"re_exec_if_replaced\n"
        f'echo "KEPT"\n',
        encoding="utf-8",
    )
    # Run once against the *old* inode while the on-disk file already changed:
    # this is the "replaced under a running watch" condition. The function must
    # re-exec the fresh file, so the KEPT marker is replaced by REEXEC_OK.
    subprocess.run(["bash", str(harness)], check=False, timeout=60)
    log_entry = log_file.read_text(encoding="utf-8", errors="ignore")
    assert "re-execing a fresh copy" in log_entry
    assert "REEXEC_OK" in log_entry  # the fresh copy actually ran

    # And when the file is unchanged, the watch keeps running (no re-exec). The
    # baseline is the inode the file has *now* (post-sync), so the function sees
    # an untouched file and stays.
    log_file2 = tmp_path / "r2.log"
    harness2 = tmp_path / "reexec-harness2.sh"
    harness2.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{log_file2}"\n'
        f'WATCH_SCRIPT_PATH="{fake}"\n'
        f"WATCH_FILE_INODE={fake.stat().st_ino}\n"
        f"re_exec_if_replaced\n"
        f'echo "KEPT"\n',
        encoding="utf-8",
    )
    done = subprocess.run(["bash", str(harness2)], capture_output=True, text=True, check=False, timeout=60)
    assert "KEPT" in done.stdout  # unchanged file: keep running, no re-exec


def test_the_watch_never_elects_its_own_subshell_as_cycler(tmp_path: pathlib.Path) -> None:
    """t-GH-601/t-GH-744: the watch's own subshells are not generations.

    2026-12-12: the dedupe gathered generations with a ``pgrep`` inside a command
    substitution. bash forks that substitution from a subshell that inherits the
    script's own command line, so pgrep found the script *and* its own subshells
    and elected the newest one — a subshell — as the cycler. Every watch start
    then retired itself immediately ("not the cycler (cycler is pid ...)"). The
    watch now gathers through a temp file, keeps its own pid in the election so
    it can win (issue #744), and drops every candidate that is a descendant of
    itself — the pgrep-shaped subshells. With no other generation alive this
    runs the real functions in a real bash whose command line matches
    NIGHT_WATCH_PATTERN and asserts that it elects *itself* (whose pid is lower
    than the subshells that inherit the same command line), never a subshell.
    """
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    # The copy must live under a directory named `scripts` and be launched as
    # `bash <abs>/scripts/night-watch.sh`, so the process command line matches
    # the pattern like a real watch started by the operator. The pattern is
    # pinned to this copy's own absolute path so a watch already running on the
    # test machine is never mistaken for another generation.
    harness_dir = tmp_path / "scripts"
    harness_dir.mkdir()
    harness_path = harness_dir / "night-watch.sh"
    out_file = tmp_path / "cycler-out.txt"
    harness_path.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{tmp_path / "r.log"}"\n'
        "WATCH_PID=$$\n"
        f'echo "SELF=[$$] CYCLER=[$(the_cycler_pid)]" > "{out_file}"\n',
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["NIGHT_WATCH_PATTERN"] = f"^bash {re.escape(str(harness_path))}$"
    subprocess.run(
        ["bash", str(harness_path)], capture_output=True, text=True, check=False, timeout=60, env=env
    )
    out = out_file.read_text(encoding="utf-8")
    self_pid = out.split("[", 1)[1].split("]", 1)[0]
    cycler = out.split("CYCLER=[", 1)[1].split("]", 1)[0]
    # Alone, this process must be the cycler — never its higher-pid subshells.
    assert cycler == self_pid, out


def test_a_fresh_watch_retires_a_real_older_generation(tmp_path: pathlib.Path) -> None:
    """t-GH-744 AC1/AC3: a fresh watch takes over from an older generation for real.

    An older bash whose command line matches the bare-watch pattern (a do_wait
    parent holding the loop) is started first, so its pid is lower than the
    fresh harness that then runs the real ``live_watch_pids`` and
    ``dedupe_watch``. The fresh watch elects itself cycler, SIGTERMs the older
    generation, logs exactly one retire line per takeover, and never logs "not
    the cycler". The pattern is pinned to exactly the two test generations, so
    a watch already running on the rig is never a candidate.
    """
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    older_dir = tmp_path / "older" / "scripts"
    older_dir.mkdir(parents=True)
    older_path = older_dir / "night-watch.sh"
    # On SIGTERM the stand-in ends its own sleep, then dies of the same signal,
    # so no orphaned sleep outlives the test (issue #4986).
    older_path.write_text(
        "trap 'kill $!; trap - TERM; kill -TERM $$' TERM\nsleep 30 &\nwait $!\n", encoding="utf-8"
    )
    older = subprocess.Popen(
        ["bash", str(older_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    # Popen returns before the child has its command line; on a busy machine the
    # watch would then search too early and find nothing (t-GH-969).
    _wait_for_cmdline(older.pid, str(older_path))
    try:
        harness_dir = tmp_path / "new" / "scripts"
        harness_dir.mkdir(parents=True)
        harness_path = harness_dir / "night-watch.sh"
        log_file = tmp_path / "takeover.log"
        harness_path.write_text(
            f'set -u\n{funcs}\nLOG="{log_file}"\nWATCH_PID=$$\ndedupe_watch\necho "KEPT"\n',
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["NIGHT_WATCH_PATTERN"] = (
            "^bash " + re.escape(str(older_path)) + "$|^bash " + re.escape(str(harness_path)) + "$"
        )
        done = subprocess.run(
            ["bash", str(harness_path)], capture_output=True, text=True, check=False, timeout=60, env=env
        )
        older.wait(timeout=5)
        log = log_file.read_text(encoding="utf-8")
        # The older generation was SIGTERMed by the fresh cycler; the fresh
        # watch survived to run the cycle.
        assert older.returncode == -15, (older.returncode, log)
        assert "KEPT" in done.stdout, done.stderr
        assert log.count("retired duplicate watch generation pid") == 1
        assert f"retired duplicate watch generation pid {older.pid}" in log
        assert "not the cycler" not in log
    finally:
        older.terminate()
        try:
            older.wait(timeout=5)
        except subprocess.TimeoutExpired:
            older.kill()


def test_ghost_delivery_processes_do_not_block_a_restart_when_the_loop_is_down(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-601: leftover t-GH processes never count as live deliveries while the loop is down.

    2026-12-11 and 2026-12-12: a hung ``tmux new-session`` client and a
    leftover tmux view carried the ``DEV-ORG t-GH-<n>`` tag after their
    delivery had died. The code-advance restart then waited on a "live
    delivery process" that could not exist, and no fresh loop was started
    until the ghost was killed by hand. The tag scan is now scoped to a
    running loop: a dead loop restarts regardless of leftover tagged
    processes, while a live loop still recognises real deliveries by tag.
    The real function runs in a real bash; a fake tagged process is started,
    and the loop-liveness check is stubbed both ways.
    """
    ghost = subprocess.Popen(
        ["bash", "-c", 'exec -a "DEV-ORG t-GH-999" sleep 15'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        funcs = (
            (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
        )
        out = tmp_path / "issues.txt"
        harness = tmp_path / "ghost-harness.sh"
        harness.write_text(
            f"set -u\n{funcs}\n"
            f'LOG="{tmp_path / "g.log"}"\n'
            f'SCRIPT_DIR="{ROOT / "scripts"}"\n'
            f'LEFTOVER_SEEN="{tmp_path / "seen"}"\nLOOP_EVENTS="{tmp_path / "follow.jsonl"}"\n'
            "loop_running() { return 1; }\n"  # loop down: ghosts must not count
            f'echo "DOWN=[$(live_delivery_issue)]" > "{out}"\n'
            "loop_running() { return 0; }\n"  # loop up: real tags still count
            f'echo "UP=[$(live_delivery_issue)]" >> "{out}"\n',
            encoding="utf-8",
        )
        done = subprocess.run(["bash", str(harness)], capture_output=True, text=True, check=False, timeout=60)
        assert done.returncode == 0, done.stderr
        lines = out.read_text(encoding="utf-8").splitlines()
        assert lines[0] == "DOWN=[]", lines  # dead loop: ghost tags are ignored
        joined_up = "\n".join(lines[1:])
        assert "GH-999" in joined_up, lines  # live loop: tags still matter
    finally:
        ghost.terminate()
        ghost.wait()


def test_the_watch_never_kills_the_loop_in_generation_dedup() -> None:
    """t-GH-601 AC3: both dedup paths scope their kills to bare watch processes.

    A restart of the watch must never kill the loop it supervises. The
    generations ``dedupe_watch`` (watch) and ``keep_one_watch`` (rescue) gather
    candidates only through the bare-watch pattern and never name ``work --loop``
    as a kill target; the loop's own kill logic is separate and matches only the
    loop pattern.
    """
    watch = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8")
    rescue = (ROOT / "scripts" / "night-rescue.sh").read_text(encoding="utf-8")
    dedupe_watch_body = watch.split("dedupe_watch()", 1)[1].split("\n}", 1)[0]
    keep_one_watch_body = rescue.split("keep_one_watch()", 1)[1].split("\n}", 1)[0]
    # The only process symbols the dedup can kill are `$WATCH_PID` / `$p` from the
    # bare-watch list; neither body names the loop's own pattern.
    assert "work --loop" not in dedupe_watch_body
    assert "work --loop" not in keep_one_watch_body
    assert "kill" in dedupe_watch_body
    assert "kill" in keep_one_watch_body


def test_the_rig_path_follows_the_watch_env_file(tmp_path: pathlib.Path) -> None:
    """The rig's own checkout, set in night-watch.env, is where the watch runs.

    On 12 December the path was fixed in the script, so a watch started from
    a rig in its own checkout measured and restarted the loop from the
    operator's working copy instead.
    """
    env_file = tmp_path / "night-watch.env"
    env_file.write_text(
        f"DEV_ORG_HOME={tmp_path}/rig\nWORKTREE_BASE={tmp_path}/rebases\nDEV_ORG_AUTONOMOUS_MERGE=specification\n",
        encoding="utf-8",
    )
    head = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    harness = tmp_path / "path-harness.sh"
    harness.write_text(
        f'set -u\nNIGHT_WATCH_LOG="{tmp_path}/night-watch.log"\n{head}\n'
        'printf "%s\\n%s\\n" "$DEV_ORG_HOME" "$WORKTREE_BASE"\n'
        "bash -c 'echo \"child=$DEV_ORG_AUTONOMOUS_MERGE\"'\n",
        encoding="utf-8",
    )
    done = subprocess.run(
        ["bash", str(harness)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={**os.environ, "NIGHT_WATCH_ENV": str(env_file)},
    )
    assert done.stdout.splitlines()[-3:] == [
        f"{tmp_path}/rig",
        f"{tmp_path}/rebases",
        "child=specification",  # a loop the watch starts inherits the switch
    ], done.stderr


# ---------------------------------------------------------------------------
# t-GH-731: the loop restarts only when a merged change needs it (DEL-R58)
# ---------------------------------------------------------------------------
# The watch used to restart the loop on every new commit, whatever changed.
# DEL-R58 narrows that to the merges that matter: the commits since the loop
# started touching the program's source (src/), its dependencies
# (pyproject.toml, uv.lock) or the scripts the loop calls (scripts/) — or a
# merged pull request asking for a restart in its body. A change to only the
# specification, documentation, tests or CI leaves the loop running and the
# watch logs why in one line. These tests drive the watch's own
# `loop_code_advanced` against a throwaway rig repository whose HEAD advances
# with the change type under test, so the exact detection runs on real git.
# The watch reads a merged pull request's body from GitHub (its own merges
# are `--auto --rebase`, so the PR body never lands in the range's commits);
# here a fake `gh` on PATH stands in for GitHub and answers with the merged
# PR list the scenario needs, so no test ever touches the live API.


def make_rig_repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A stand-in rig checkout with one tracked source file, on main."""
    work = tmp_path / "rig"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    (work / "src").mkdir()
    (work / "src" / "app.py").write_text("BASE\n", encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "base")
    return work


def add_commit(work: pathlib.Path, body: str, files: dict[str, str]) -> str:
    """Commit ``files`` (path -> content) on the rig's HEAD with the given body.

    Returns the new HEAD SHA. A caller writes new files by first creating them,
    so this helper only stages and commits what ``files`` names after creation.
    """
    for rel, content in files.items():
        target = work / rel
        # A path with a subdirectory must exist before writing into it.
        if rel.count("/"):
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        git(work, "add", rel)
    git(work, "commit", "-q", "-m", "change", "-m", body)
    return git(work, "rev-parse", "HEAD").stdout.strip()


def advance_sha(work: pathlib.Path) -> str:
    """The rig's current HEAD SHA."""
    return git(work, "rev-parse", "HEAD").stdout.strip()


def merged_after_now_iso() -> str:
    """A PR merged moment a moment from now, as GitHub writes ``mergedAt``.

    The window the watch uses starts at the commit the loop started with,
    which the tests just created (committer time = now); a merged PR "now
    plus a minute" is unambiguously inside it.
    """
    return (datetime.now(UTC) + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def merged_before_now_iso() -> str:
    """A PR merged an hour ago, before the loop started with its commit."""
    return (datetime.now(UTC) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def install_fake_gh(tmp_path: pathlib.Path, merged_prs: str) -> pathlib.Path:
    """A fake ``gh`` on PATH answering the watch's merged-PR read.

    The watch reads a merged pull request's body through one bounded
    ``gh pr list --state merged`` call (the PR body never lands in the
    range's commits — dev-org merges its own PRs with ``--auto --rebase``,
    DEL-R58). The fake ignores the flags and prints the canned JSON list
    from a file, and touches a marker when called, so a test can prove the
    read genuinely ran instead of the path check short-circuiting it.
    Returns the marker path.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    json_file = tmp_path / "merged-prs.json"
    json_file.write_text(merged_prs, encoding="utf-8")
    marker = tmp_path / "gh-called"
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        "# A fake gh for the watch's merged-PR read: emulate `gh pr list\n"
        "# --state merged --jq '.[] | select(.mergedAt >= WINDOW) | .body'`\n"
        "# over the canned merged PR list (real gh prints one body per line,\n"
        "# which is the shape the watch's per-line trailer check expects), and\n"
        "# record that the read ran.\n"
        '[ -n "${FAKE_GH_MARKER:-}" ] && : >"$FAKE_GH_MARKER"\n'
        'window=$(printf "%s " "$@" | sed -n \'s/.*>=\\s*"\\([^"]*\\)".*/\\1/p\')\n'
        'python3 - "$FAKE_GH_JSON" "$window" <<\'PY\'\n'
        "import json, sys\n"
        "prs = json.load(open(sys.argv[1]))\n"
        "window = sys.argv[2]\n"
        "for pr in prs:\n"
        "    if pr.get('mergedAt', '') >= window:\n"
        "        print(pr.get('body', ''))\n"
        "PY\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    return marker


def run_advance_detection(
    tmp_path: pathlib.Path,
    work: pathlib.Path,
    base: str,
    *,
    preserve_state: bool = False,
    merged_prs_json: str | None = None,
) -> tuple[subprocess.CompletedProcess[str], pathlib.Path]:
    """Drive ``loop_code_advanced`` with the rig's HEAD and the loop started at ``base``.

    The night-watch functions are sourced up to (but not including) the
    health/dispatch body, exactly like the other harnesses; ``DEV_ORG_HOME``
    points at the throwaway rig so the restart decision reads the real git
    range ``base..HEAD``, and liveness/kill/start are stubbed so the decision
    under test is the watch's own detection, never a real loop or delivery.
    ``preserve_state`` keeps whatever ``last_seen`` the previous invocation
    wrote, modelling a later round of the same live watch rather than a fresh
    process. ``merged_prs_json`` is the merged pull request list the watch's
    merged-PR read must see (a fake ``gh`` on PATH answers with it; the
    default empty list keeps every call hermetic — never the live API).
    Returns the harness result and the fake-gh marker path.
    """
    state = tmp_path / "loop-code-state"
    if not preserve_state:
        state.write_text(f"started={base}\n", encoding="utf-8")
    marker = install_fake_gh(tmp_path, merged_prs_json if merged_prs_json is not None else "[]")
    env = dict(os.environ)
    env["FAKE_GH_MARKER"] = str(marker)
    env["FAKE_GH_JSON"] = str(tmp_path / "merged-prs.json")
    env["PATH"] = f"{tmp_path}/bin:{env.get('PATH', '/usr/bin:/bin')}"
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    harness = tmp_path / "advance-harness.sh"
    harness.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{tmp_path}/night-watch.log"\nBLOCKED_FILE="{tmp_path}/BLOCKED.md"\n'  # never the rig's notice
        f"LOOP_CODE_STATE={state}\n"
        f"DEV_ORG_HOME={work}\n"
        f"BLOCKED_FILE={tmp_path}/BLOCKED.md\n"
        f"live_trace_session() {{ printf '%s\\n' ''; }}\n"
        f"live_delivery_running() {{ false; }}\n"
        f"kill_loop_processes() {{ echo 'KILL'; }}\n"
        f"start_loop_without_stepping_on_live_delivery() {{ echo 'START'; }}\n"
        f"if loop_code_advanced; then echo HANDLED; else echo WAITED; fi\n"
        f'echo "STATE:"; cat {state}\n',
        encoding="utf-8",
    )
    done = subprocess.run(
        ["bash", str(harness)], capture_output=True, text=True, timeout=60, check=False, env=env
    )
    return done, marker


def test_a_merge_touching_source_restarts_the_loop(tmp_path: pathlib.Path) -> None:
    """AC1: a change to the program's source (src/) earns a graceful restart.

    The rig advances from ``base`` to ``head`` by changing src/app.py. The
    watch must decide a restart is needed and request the graceful interrupt,
    exactly as it did before — this is the case today's aborted fix would have
    missed had it been applied to every commit.
    """
    work = make_rig_repo(tmp_path)
    base = advance_sha(work)
    add_commit(work, "a real source change", {"scripts/app.sh": "", "src/app.py": "NEW\n"})
    head = advance_sha(work)

    done, _ = run_advance_detection(tmp_path, work, base)

    lines = done.stdout.splitlines()
    assert "HANDLED" in lines  # the loop is asked to restart
    assert "graceful restart at the next cycle boundary" in (tmp_path / "night-watch.log").read_text(
        encoding="utf-8", errors="ignore"
    )
    assert f"requested={head}" in done.stdout  # the restart is recorded in state
    assert "only spec, documentation, tests or CI changed" not in done.stdout


def test_a_spec_docs_test_or_ci_merge_leaves_the_loop_running(tmp_path: pathlib.Path) -> None:
    """AC2: change to only spec/documentation/tests/CI => loop keeps running.

    12 December: most merges were exactly this. The watch must not restart; it
    logs one line saying why, and the log line appears once, not on every round
    (the judged head is remembered).
    """
    work = make_rig_repo(tmp_path)
    base = advance_sha(work)
    add_commit(
        work,
        "document the lookup contract",
        {"spec/delivery.md": "# spec\n", ".github/workflows/ci.yml": "test\n"},
    )

    done, _ = run_advance_detection(tmp_path, work, base)

    lines = done.stdout.splitlines()
    assert "WAITED" in lines  # no restart
    assert "HANDLED" not in lines
    assert "requested=" not in done.stdout  # nothing pending in state
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8", errors="ignore")
    assert "only spec, documentation, tests or CI changed" in log  # the why, in one line

    # Driving the same advance again (the same head) must not re-log the reason:
    # the live watch remembers the judged head in ``last_seen`` and logs once.
    log_before = (tmp_path / "night-watch.log").read_text(encoding="utf-8", errors="ignore")
    run_advance_detection(tmp_path, work, base, preserve_state=True)
    log_after = (tmp_path / "night-watch.log").read_text(encoding="utf-8", errors="ignore")
    assert log_after.count("only spec, documentation, tests or CI changed") == log_before.count(
        "only spec, documentation, tests or CI changed"
    )  # the judged head is remembered, so the reason is not re-logged


def test_a_merged_pr_body_that_asks_for_a_restart_restarts_the_loop(
    tmp_path: pathlib.Path,
) -> None:
    """AC1/AC3: a merged PR asking for a restart restarts, even over no source.

    The body's ``Restart: yes`` trailer is the explicit ask DEL-R58 lets a
    pull request state; a docs-only change carrying it must still restart the
    loaded loop (a config semantic the loop's loaded session has to pick up).
    """
    work = make_rig_repo(tmp_path)
    base = advance_sha(work)
    add_commit(
        work,
        "Flip a config semantic.\n\nRestart: yes",
        {"spec/black-box.md": "x\n"},
    )
    head = advance_sha(work)

    done, _ = run_advance_detection(tmp_path, work, base)

    lines = done.stdout.splitlines()
    assert "HANDLED" in lines  # the body's request answers yes
    assert f"requested={head}" in done.stdout
    assert "only spec, documentation, tests or CI changed" not in done.stdout


def test_a_merged_pr_body_that_does_not_ask_leaves_the_loop_running(tmp_path: pathlib.Path) -> None:
    """AC1/AC3 control: a docs merge not asking for a restart does not restart.

    The two bodies differ only in the restart request; the change (a docs-only
    edit) is identical, so the test proves the *body* is what tips the decision,
    not the files touched.
    """
    work = make_rig_repo(tmp_path)
    base = advance_sha(work)
    add_commit(work, "Document only, no restart needed", {"spec/black-box.md": "x\n"})

    done, _ = run_advance_detection(tmp_path, work, base)

    lines = done.stdout.splitlines()
    assert "WAITED" in lines  # no restart without the body's request
    assert "requested=" not in done.stdout


def test_a_merged_pr_listed_by_gh_that_asks_for_a_restart_restarts_the_loop(
    tmp_path: pathlib.Path,
) -> None:
    """AC1/AC3: a merged pull request's own body asks => restart, even doc-only.

    dev-org merges its own pull requests with ``gh pr merge --auto --rebase``
    (DEL-R58), so a merged PR's body never lands in the range's commits. The
    watch must read the merged pull requests from GitHub itself: a docs-only
    merge whose merged PR carries the ``Restart: yes`` trailer restarts the
    loop, exactly like the commit body does under a squash merge. The fake
    ``gh`` answers for GitHub, so the decision is the watch's real read.
    """
    work = make_rig_repo(tmp_path)
    base = advance_sha(work)
    add_commit(work, "Flip a config semantic in docs", {"spec/black-box.md": "x\n"})
    head = advance_sha(work)
    merged_prs = json.dumps(
        [
            {
                "number": 12,
                "mergedAt": merged_after_now_iso(),
                "body": "Flip a config semantic.\n\nRestart: yes",
            }
        ]
    )

    done, marker = run_advance_detection(tmp_path, work, base, merged_prs_json=merged_prs)

    assert marker.exists()  # the merged-PR read really ran (not just a local path check)
    lines = done.stdout.splitlines()
    assert "HANDLED" in lines  # the merged PR's body answers yes
    assert f"requested={head}" in done.stdout
    assert "only spec, documentation, tests or CI changed" not in done.stdout


def test_a_merged_pr_listed_by_gh_without_a_restart_ask_leaves_the_loop_running(
    tmp_path: pathlib.Path,
) -> None:
    """AC1/AC3 control: a merged PR that does not ask leaves the loop running.

    The merged PR is real and merged inside the window, but its body does not
    contain the explicit ask — the loop keeps running and the watch logs why
    in one line, exactly as for a commit body that does not ask.
    """
    work = make_rig_repo(tmp_path)
    base = advance_sha(work)
    add_commit(work, "Document only", {"spec/black-box.md": "x\n"})
    merged_prs = json.dumps(
        [
            {
                "number": 13,
                "mergedAt": merged_after_now_iso(),
                "body": "Document the lookup contract; no restart needed.",
            }
        ]
    )

    done, marker = run_advance_detection(tmp_path, work, base, merged_prs_json=merged_prs)

    assert marker.exists()  # the merged-PR read genuinely ran
    lines = done.stdout.splitlines()
    assert "WAITED" in lines  # a PR without the ask is not a restart request
    assert "requested=" not in done.stdout
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8", errors="ignore")
    assert "only spec, documentation, tests or CI changed" in log  # the why, in one line


def test_a_merged_pr_merged_before_the_loop_started_does_not_restart(
    tmp_path: pathlib.Path,
) -> None:
    """AC1: only PRs merged since the loop started count for the ask.

    The merged-PR read filters to PRs merged at-or-after the commit the
    running loop started with ("merged since it started", mirroring the
    commit range). A merged PR whose ``Restart: yes`` body would restart,
    but that merged *before* that commit, is already part of what the loop
    started on — it must not restart the loop.
    """
    work = make_rig_repo(tmp_path)
    base = advance_sha(work)
    add_commit(work, "Document only", {"spec/black-box.md": "x\n"})
    merged_prs = json.dumps(
        [
            {
                "number": 9,
                "mergedAt": merged_before_now_iso(),
                "body": "Fold in the old merge.\n\nRestart: yes",
            }
        ]
    )

    done, marker = run_advance_detection(tmp_path, work, base, merged_prs_json=merged_prs)

    assert marker.exists()  # the merged-PR read ran and applied the window
    lines = done.stdout.splitlines()
    assert "WAITED" in lines  # a pre-loop merge does not restart the loop
    assert "requested=" not in done.stdout


def _wait_for_cmdline(pid: int, needle: str, *, limit_s: float = 10.0) -> None:
    """Wait until process ``pid`` shows ``needle`` in its command line (t-GH-969)."""
    cmdline = pathlib.Path(f"/proc/{pid}/cmdline")
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        try:
            if needle in cmdline.read_bytes().decode(errors="replace"):
                return
        except OSError:
            pass
        time.sleep(0.02)
    msg = f"process {pid} never showed {needle!r} in its command line"
    raise AssertionError(msg)


def test_a_test_copy_in_another_folder_never_wins_the_election(tmp_path: pathlib.Path) -> None:
    """t-GH-1081: a script-shaped process in another folder is not a generation.

    Twice on 15 to 16 December a copy of this script run by the test suite, as
    ``bash <tmp>/scripts/night-watch.sh``, matched the bare-watch pattern with a
    newer pid, won the election, and the real watch retired itself. Here a
    harness starts such a copy, orphaned and in another folder, and still elects
    itself.
    """
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    copy_dir = tmp_path / "elsewhere" / "scripts"
    copy_dir.mkdir(parents=True)
    copy_path = copy_dir / "night-watch.sh"
    copy_path.write_text("sleep 20\n", encoding="utf-8")
    home = tmp_path / "home"
    (home / "scripts").mkdir(parents=True)
    harness_path = home / "scripts" / "night-watch.sh"
    out_file = tmp_path / "cycler-out.txt"
    harness_path.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{tmp_path / "r.log"}"\n'
        "WATCH_PID=$$\n"
        f'( (cd "{copy_dir.parent}" && exec bash "{copy_path}") & )\n'
        "sleep 1\n"
        f'echo "SELF=[$$] CYCLER=[$(the_cycler_pid)]" > "{out_file}"\n',
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["NIGHT_WATCH_PATTERN"] = (
        "^bash " + re.escape(str(copy_path)) + "$|^bash " + re.escape(str(harness_path)) + "$"
    )
    try:
        subprocess.run(
            ["bash", str(harness_path)],
            cwd=home,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            env=env,
        )
        out = out_file.read_text(encoding="utf-8")
        self_pid = out.split("[", 1)[1].split("]", 1)[0]
        cycler = out.split("CYCLER=[", 1)[1].split("]", 1)[0]
        assert cycler == self_pid, out
    finally:
        subprocess.run(["pkill", "-f", f"^bash {copy_path}$"], check=False)


# ---------------------------------------------------------------------------
# t-GH-1220: a tag process older than the running loop is a leftover
# ---------------------------------------------------------------------------

#: The running loop's pid and age in the simulated process table.
LOOP_PID, LOOP_AGE_S = 100, 3600
#: The leftover tmux server of 16 December: started days before the loop.
LEFTOVER_PID, LEFTOVER_AGE_S = 4242, 4 * 86400
#: A delivery the running loop started a minute ago.
FRESH_PID, FRESH_AGE_S = 5151, 60


def run_leftover_restart(tmp_path: pathlib.Path, *, tag_pid: int, tag_age_s: int, issue: int) -> str:
    """Drive the code-advance restart with one tag process in a simulated table.

    ``pgrep`` and ``ps`` are shell functions that describe a running loop and
    one ``DEV-ORG t-GH-<issue>`` process of the given age, so the real
    ``live_delivery_issue`` and the leftover module decide, not whatever runs
    on this machine. ``kill`` and the loop's kill and start are stubbed to echo,
    so the harness shows every process the watch would have touched. The
    restart was asked for past its bound, so only a live delivery can hold it.
    """
    state = tmp_path / "loop-code-state"
    state.write_text("started=oldcode\nrequested=newcode\nasked_at=1000000\n", encoding="utf-8")
    funcs = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
    harness = tmp_path / "leftover-harness.sh"
    harness.write_text(
        f"set -u\n{funcs}\n"
        f'LOG="{tmp_path}/night-watch.log"\n'
        f'SCRIPT_DIR="{ROOT / "scripts"}"\n'
        f'LEFTOVER_SEEN="{tmp_path}/leftovers"\n'
        f"LOOP_CODE_STATE={state}\n"
        f"DEV_ORG_HOME={ROOT}\nLOOP_EVENTS={tmp_path}/follow.jsonl\n"  # the test's trace (issue #1302)
        "now_s() { echo 1002000; }\n"
        "live_trace_session() { :; }\n"
        "pgrep() {\n"
        '  case "$*" in\n'
        f'    *"DEV-ORG t-GH-"*) echo "{tag_pid} tmux new-session -s DEV-ORG t-GH-{issue}" ;;\n'
        '    *"dev-org follow"*) return 1 ;;\n'
        f"    *) echo {LOOP_PID} ;;\n"
        "  esac\n"
        "}\n"
        "ps() {\n"
        '  case "${@: -1}" in\n'
        f"    {LOOP_PID}) echo {LOOP_AGE_S} ;;\n"
        f"    {tag_pid}) echo {tag_age_s} ;;\n"
        "  esac\n"
        "}\n"
        'kill() { echo "KILL-PID $*"; }\n'
        "kill_loop_processes() { echo 'KILL'; }\n"
        "start_loop_without_stepping_on_live_delivery() { echo 'START'; }\n"
        "for _ in 1 2; do\n"
        "  if loop_code_advanced; then echo HANDLED; else echo WAITED; fi\n"
        "done\n"
        'cat "$LOG" 2>/dev/null || true\n',
        encoding="utf-8",
    )
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_a_tag_process_older_than_the_loop_is_ignored_and_the_restart_goes_ahead(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-1220 AC1/AC3: a days-old tag process no longer holds the restart.

    On 16 December a tmux server started on 12 December for issue #407 still
    carried ``DEV-ORG t-GH-407`` and held the code-advance restart 147 times.
    A tag process that started before the running loop cannot be its delivery:
    it is logged once as a leftover, and the restart goes ahead.
    """
    out = run_leftover_restart(tmp_path, tag_pid=LEFTOVER_PID, tag_age_s=LEFTOVER_AGE_S, issue=407)

    lines = out.splitlines()
    assert "HANDLED" in lines, out  # the restart was no longer held
    assert "START" in lines, out  # a fresh loop was started on the new code
    assert "code-advance restart still waiting (live delivery process)" not in out
    notice = f"leftover tag process {LEFTOVER_PID} for #407 ignored"
    assert out.count(notice) == 1, out  # logged once, though the watch looked twice


def test_the_watch_never_kills_a_leftover_tag_process(tmp_path: pathlib.Path) -> None:
    """t-GH-1220 AC2: the leftover is only no longer counted, never killed.

    The leftover may be the shared tmux server (AGENTS.md: never touch tmux),
    so the watch must not signal it. The only kill in the harness is the
    loop's own, and the leftover module holds no kill at all.
    """
    out = run_leftover_restart(tmp_path, tag_pid=LEFTOVER_PID, tag_age_s=LEFTOVER_AGE_S, issue=407)

    assert "KILL-PID" not in out, out  # no process was signalled by pid
    module = (ROOT / "scripts" / "night-watch-leftover.sh").read_text(encoding="utf-8")
    code = "\n".join(line for line in module.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"\b(kill|pkill|killall)\b", code)  # the module never kills


def test_a_tag_process_younger_than_the_loop_still_holds_the_restart(tmp_path: pathlib.Path) -> None:
    """t-GH-1220 AC3: a delivery the running loop started still holds the restart.

    The age check must not open the door to a restart over real work: a tag
    process that started after the loop is its live delivery, and the restart
    keeps waiting for it without any leftover notice.
    """
    out = run_leftover_restart(tmp_path, tag_pid=FRESH_PID, tag_age_s=FRESH_AGE_S, issue=555)

    lines = out.splitlines()
    assert lines.count("WAITED") == 2, out  # the restart is held both times
    assert "START" not in lines, out
    assert "code-advance restart still waiting (live delivery process)" in out
    assert "leftover tag process" not in out
