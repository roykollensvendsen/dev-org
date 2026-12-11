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

log() {
    printf '%s %s\n' "$(date '+%H:%M:%S')" "rescue: $*" >>"$LOG"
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
    # stashes); the operator ends the pass by starting a fresh watch.
    clear_stop_marker
    clear_blocked_notice
    log "rig reconciled; start the watch with: env -u OPENAI_API_KEY nohup bash scripts/night-watch.sh &"
    return 0
}

rescue
