# shellcheck shell=bash
# Sourced by scripts/night-watch-loop-pid.sh: a loop that said it stopped but
# whose process lives on is stopped by the watch (issue #5731).
#
# On 29.12 the loop wrote `loop.stopped` at 10.00, yet its process still ran at
# 10.10: a slow step it had cut short held the exit. The watch waits for the
# old loop to end before it starts a new one, so nothing was delivered.
# Uses the watch's ``log``, ``LOOP_EVENTS`` and ``is_loop_process``.

#: How long a loop may live on after its `loop.stopped` before the watch stops it.
LOOP_LINGER_S="${LOOP_LINGER_S:-120}"

#: The newest `loop.stopped` on the trace, as ``<pid> <epoch seconds>``, or nothing.
last_stopped_loop() {
    local line pid at
    line=$(grep '"loop.stopped"' "$LOOP_EVENTS" 2>/dev/null | tail -1)
    [ -n "$line" ] || return 0
    pid=$(printf '%s' "$line" | sed -n 's/.*"payload": *{\(.*\)/\1/p' | grep -o '"pid": *[0-9]*' | head -1 | grep -o '[0-9]*$')
    at=$(printf '%s' "$line" | sed -n 's/.*"occurred_at": *"\([^"]*\)".*/\1/p')
    at=$(date -d "$at" +%s 2>/dev/null || echo 0)
    [ -n "$pid" ] && [ "$at" -gt 0 ] && printf '%s %s\n' "$pid" "$at"
    return 0
}

#: Write a `loop.linger` event: the lingering loop's pid and its seconds since `loop.stopped`.
journal_loop_linger() {
    local at
    at=$(date -u '+%Y-%m-%dT%H:%M:%S+00:00')
    printf '{"schema": "dev-org.event.v1", "event_type": "loop.linger", "task_id": "", "title": "", "source": "night-watch", "occurred_at": "%s", "payload": {"pid": %s, "since_stopped_s": %s}}\n' \
        "$at" "$1" "$2" >>"$LOOP_EVENTS" 2>/dev/null || true
}

#: Stop a loop process still alive ``LOOP_LINGER_S`` seconds after its own
#: `loop.stopped`. Only the pid that event names is stopped, and only while it
#: still runs the loop's command; the loop's engine sessions are spared.
stop_lingering_loop() {
    local found pid at since
    found=$(last_stopped_loop)
    [ -n "$found" ] || return 0
    read -r pid at <<<"$found"
    is_loop_process "$pid" || return 0
    since=$(( $(date +%s) - at ))
    [ "$since" -ge "$LOOP_LINGER_S" ] || return 0
    journal_loop_linger "$pid" "$since"
    kill -9 "$pid" 2>/dev/null
    log "stopped lingering loop (pid $pid): alive ${since}s after its loop.stopped"
}
