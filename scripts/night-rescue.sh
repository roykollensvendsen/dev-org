#!/usr/bin/env bash
# Reconcile the night rig after a blockage so a fresh watch resumes cleanly.
#
# The night blockage script (scripts/night-blockage.sh) writes a BLOCKED notice
# whose *first* resume command is this script: after the operator fixes the
# cause (frees disk, stashes aborted work, clears the grind), this reconciles
# the state a fresh watch would otherwise trip over, and only then is the fresh
# watch started. It never kills the delivery loop and never deletes work: an
# aborted worktree's uncommitted work is preserved as a stash in the shared
# repository (the delivery path's own self-heal, t-GH-524), and a stale
# `dev-org interrupt` stop-marker (which would stop the fresh loop at its first
# boundary) is consumed exactly as the loop itself consumes it.
#
# It also enforces the watch's one-watch rule (issue #601): the cron relaunches
# the watch every half hour, and older generations that started the loop and now
# sit in do_wait holding it as a parent never die on their own. The rescue keeps
# exactly the watch that owns the cycle — the *cycler*, the youngest generation —
# and retires the do_wait parents with SIGTERM, so a fresh start never carries a
# dead duplicate and no manual kill is needed. The rule keeps the same invariant
# as the watch's own startup dedup, and it never touches the delivery loop.
#
# Every path is overridable through environment variables so a test can run it
# against throwaway state without touching the live rig.
set -u

LOG="${NIGHT_WATCH_LOG:-$HOME/.config/dev-org/night-watch.log}"
BLOCKED_FILE="${BLOCKED_FILE:-$HOME/.config/dev-org/BLOCKED.md}"
#: The loop's stop-marker: a `dev-org interrupt` writes one, the loop consumes
#: it at its boundary. A stale one (from an interrupt that killed an old loop
#: but was never consumed) stops a fresh loop at its first boundary, so the
#: rescue consumes it before a fresh start (issue #225, #601).
STOP_MARKER="${STOP_MARKER:-$HOME/.local/state/dev-org/loop-stop}"
#: Where an aborted delivery's uncommitted work is already stashed by the
#: delivery's own self-heal (the shared repository), so the rescue never
#: discards it.
DEV_ORG_HOME="${RESCUE_DEV_ORG_HOME:-/home/roy/dev-org-natt}"

#: The bare watch only the main supervisory loop matches; a ``--health`` one-shot
#: call never does, so the one-watch rule counts real generations, not the cron's
#: health checks. Kept identical to the watch's own pattern.
NIGHT_WATCH_PATTERN="${NIGHT_WATCH_PATTERN:-^bash [^ ]*scripts/night-watch\.sh$}"
#: Test hooks: a regression test injects a fake generation set (space- or
#: newline-separated pids) instead of a live ``pgrep``, and sets ``NIGHT_KILL``
#: to 0 to make ``keep_one_watch`` only report what it would do (never signal a
#: real process).
TEST_WATCH_PIDS="${TEST_WATCH_PIDS:-}"
NIGHT_KILL="${NIGHT_KILL:-1}"

log() {
    printf '%s %s\n' "$(date '+%H:%M:%S')" "rescue: $*" >>"$LOG"
}

# ---------------------------------------------------------------------------
# The one-watch rule (issue #601): keep the cycler, never the do_wait parent
# ---------------------------------------------------------------------------
# The cycler election is byte-identical to the watch's own (scripts/night-watch
# .sh), so watch and rescue share one invariant and cannot drift: the cycler is
# the youngest-generation watch (the newest one the cron/rescue started, which is
# the one that actually runs the cycle), and the older do_wait parents are the
# duplicates to retire.
live_watch_pids() {
    if [ -n "$TEST_WATCH_PIDS" ]; then
        printf '%s\n' "$TEST_WATCH_PIDS"
    else
        pgrep -f "$NIGHT_WATCH_PATTERN" 2>/dev/null
    fi
}

#: The cycler among a set of watch pids: the newest generation (highest pid).
select_cycler() {
    printf '%s\n' "$@" | sort -n | tail -1
}

#: The pid of the current cycler, empty when no bare watch is running.
the_cycler_pid() {
    select_cycler $(live_watch_pids)
}

#: Enforce the one-watch rule: keep exactly the cycler (the watch that owns the
#: cycle) and retire the do_wait parents with SIGTERM. Never touches the delivery
#: loop — only bare watch processes matched by NIGHT_WATCH_PATTERN are named,
#: never ``work --loop``. A dry run (NIGHT_KILL=0, for tests) reports what it
#: would do and signals nothing.
keep_one_watch() {
    local cyl p
    cyl=$(the_cycler_pid)
    if [ -z "$cyl" ]; then
        log "no running watch to keep; start a fresh watch after this rescue"
        return 0
    fi
    log "one-watch rule: keeping the cycler pid $cyl"
    for p in $(live_watch_pids); do
        [ "$p" = "$cyl" ] && continue
        if [ "$NIGHT_KILL" = "1" ]; then
            kill "$p" 2>/dev/null
            log "retired duplicate watch generation pid $p"
        else
            log "would retire duplicate watch generation pid $p"
        fi
    done
}

clear_stop_marker() {
    # A stale stop-marker stops a fresh loop at its first boundary; the rescue
    # consumes it (the same way the loop's own `work --loop` consumes a stop it
    # honored) so a fresh start is not instantly stopped by yesterday's request.
    if [ -f "$STOP_MARKER" ]; then
        rm -f "$STOP_MARKER"
        log "consumed a stale loop stop-marker at $STOP_MARKER"
    fi
}

clear_blocked_notice() {
    # The blockage that blocked the night is cleared by the *operator's* fix
    # (the cause it names). This script does not judge the fix: it only clears
    # the notice once the night's own blockage check agrees the state is
    # healthy, so a notice is never silently dropped while the cause remains.
    if bash "$DEV_ORG_HOME/scripts/night-blockage.sh"; then
        rm -f "$BLOCKED_FILE"
        log "blockage notice cleared; the rig is healthy again"
    else
        log "blockage notice kept: the state still needs the operator"
        return 1
    fi
}

rescue() {
    # Reconcile the rig at a fresh-start boundary: consume a stale stop-marker,
    # then clear the blocked notice once the state is actually healthy. Nothing
    # here kills the loop or removes work (the delivery self-heal owns the
    # stashes); the one-watch rule keeps the cycler and retires stale duplicate
    # generations, and the operator ends the pass by starting a fresh watch.
    clear_stop_marker
    clear_blocked_notice
    keep_one_watch
    log "rig reconciled; start the watch with: env -u OPENAI_API_KEY nohup bash scripts/night-watch.sh &"
    return 0
}

rescue
