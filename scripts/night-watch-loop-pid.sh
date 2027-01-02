# shellcheck shell=bash
# Sourced by scripts/night-watch.sh: the watch knows its own loop by the pid
# it recorded when it started that loop, and nothing else (issue #2256).
#
# On 20 December the loop was killed outright twice while main stood still.
# The watch used to kill every process on the machine matching the loop's
# command line, so any copy of the watch (a test harness in a delivery's
# checks) could take the real loop down. It also logged the newest
# `loop.stopped` on the trace as the dead loop's reason, even when that event
# was written by an earlier loop. Uses the watch's ``log`` and ``LOOP_EVENTS``.

#: Where the watch records the pid and start time of the loop it started.
LOOP_PID_FILE="${LOOP_PID_FILE:-${DEVORG_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/dev-org}/loop-pid}"
#: Where the loop leaves its exit code when it ends (issue #1826).
LOOP_EXIT="${LOOP_EXIT:-${DEVORG_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/dev-org}/loop-exit}"

#: A loop that lives on after its `loop.stopped` is stopped (issue #5731).
. "$(dirname "${BASH_SOURCE[0]}")/night-watch-linger.sh" 2>/dev/null || stop_lingering_loop() { return 0; }

#: Record the pid of the loop the watch just started, and when it started.
record_loop_pid() {
    mkdir -p "$(dirname "$LOOP_PID_FILE")"
    printf 'pid=%s\nstarted=%s\n' "$1" "$(date +%s)" >"$LOOP_PID_FILE"
}

recorded_loop_field() {
    sed -n "s/^$1=//p" "$LOOP_PID_FILE" 2>/dev/null | tail -1
}

#: Whether a pid is a live loop process (guards against a reused pid).
is_loop_process() {
    tr '\0' ' ' <"/proc/$1/cmdline" 2>/dev/null | grep -q -- "dev-org work --loop"
}

#: The recorded pid and those of its descendants that run the loop command,
#: children first. Engine sessions under the loop do not match and are spared.
own_loop_pids() {
    local pid="$1" child
    for child in $(pgrep -P "$pid" 2>/dev/null); do own_loop_pids "$child"; done
    is_loop_process "$pid" && echo "$pid"
    return 0
}

#: Where each loop registers itself (t-GH-1200). A loop adds ``guard_passed``
#: to its record once its start guard has let it run (issue #5505).
LOOP_RECORDS="${LOOP_RECORDS:-${DEVORG_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/dev-org}/loops}"
#: How long the rig waits for a starting loop at most: a loop on older code
#: never writes the field, and must not hold the rig back for ever.
RIG_GUARD_WAIT_S="${RIG_GUARD_WAIT_S:-900}"

#: Whether the loop this watch started is alive and has not yet passed its
#: start guard. On 28.12 the watch moved the checkout while a fresh loop's
#: guard read it, and the guard refused a loop that was current.
loop_still_starting() {
    local pid started p alive=""
    pid=$(recorded_loop_field pid)
    started=$(recorded_loop_field started)
    [ -n "$pid" ] || return 1
    [ $(( $(date +%s) - ${started:-0} )) -lt "$RIG_GUARD_WAIT_S" ] || return 1
    for p in $(own_loop_pids "$pid"); do
        grep -q '"guard_passed": *true' "$LOOP_RECORDS/$p.json" 2>/dev/null && return 1
        alive=yes
    done
    [ -n "$alive" ]
}

#: Whether the rig must wait for a starting loop this round; logs the reason
#: once per loop, remembered in a marker beside the pid file.
rig_waits_for_loop() {
    local marker pid
    marker="$(dirname "$LOOP_PID_FILE")/rig-waits-for-loop"
    loop_still_starting || { rm -f "$marker"; return 1; }
    pid=$(recorded_loop_field pid)
    if [ "$(cat "$marker" 2>/dev/null)" != "$pid" ]; then
        log "rig waits: loop $pid has not passed its start guard yet"
        printf '%s\n' "$pid" >"$marker"
    fi
    return 0
}

#: Kill only the loop this watch started, found by its recorded pid. Never a
#: pattern over every process on the machine: a second loop with the same
#: command line (another rig, a test harness) is left alone.
kill_loop_processes() {
    local pid p
    pid=$(recorded_loop_field pid)
    if [ -z "$pid" ] || ! is_loop_process "$pid"; then
        log "kill skipped: no live loop recorded by this watch (pid ${pid:-none})"
        return 0
    fi
    for p in $(own_loop_pids "$pid"); do kill -9 "$p" 2>/dev/null; done
    log "killed own loop (pid $pid)"
}

#: Where the watch remembers the loop it last logged as quiet.
QUIET_MARKER="$(dirname "$LOOP_PID_FILE")/loop-quiet"

#: Log once that the loop is quiet, and leave it running: silence alone never
#: ends an attempt (DEL-R18, issue #6768). The marker holds the loop's pid.
note_quiet_loop() {
    local pid
    pid=$(pgrep -f "$LOOP_PATTERN" | head -1)
    [ "$(cat "$QUIET_MARKER" 2>/dev/null)" = "$pid" ] && return 0
    log "loop quiet: no event for >${QUIET_AFTER_S}s and no live session; left running (pid ${pid:-none})"
    mkdir -p "$(dirname "$QUIET_MARKER")"
    printf '%s\n' "$pid" >"$QUIET_MARKER"
}

#: Forget the quiet note once the loop writes again, so a later quiet spell is logged.
forget_quiet_loop() {
    rm -f "$QUIET_MARKER"
}

#: The reason of the newest `loop.stopped` written at or after ``$1`` (epoch
#: seconds), or nothing when no such event is on the trace.
stop_reason_since() {
    local since="$1" line at
    [ -n "$since" ] || return 0
    while IFS= read -r line; do
        at=$(printf '%s' "$line" | sed -n 's/.*"occurred_at": *"\([^"]*\)".*/\1/p')
        at=$(date -d "$at" +%s 2>/dev/null || echo 0)
        [ "$at" -ge "$since" ] || continue
        printf '%s' "$line" | sed -n 's/.*"reason": *"\(\([^"\\]\|\\.\)*\)".*/\1/p'
        return 0
    done < <(grep '"loop.stopped"' "$LOOP_EVENTS" 2>/dev/null | tail -20 | tac)
}

#: Log how the old loop ended before a new one starts: its exit code from the
#: file it left, and the reason of a `loop.stopped` written after it started.
#: A loop killed outright leaves neither, so the log says it was likely killed
#: rather than blaming an earlier loop's reason.
log_old_loop_end() {
    local code="unknown" reason
    if [ -f "$LOOP_EXIT" ]; then
        code=$(sed -n 's/^code=//p' "$LOOP_EXIT" | tail -1)
        rm -f "$LOOP_EXIT"
    fi
    reason=$(stop_reason_since "$(recorded_loop_field started)")
    log "old loop ended: exit code ${code:-unknown}; reason: ${reason:-none written after it started, likely killed}"
}
