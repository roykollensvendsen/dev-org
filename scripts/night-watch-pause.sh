#!/usr/bin/env bash
# The operator's pause for planned work (issue #6640), sourced by night-watch.sh.
#
# `dev-org pause --reason TEXT` stops the loop and writes a pause record in the
# shared state folder; `dev-org resume` removes it. While the record exists the
# watch starts no loop, restarts none, and logs `paused: <reason>` once a round.

LOOP_PAUSE="${LOOP_PAUSE:-${DEVORG_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/dev-org}/loop-paused.json}"

#: The pause's reason, read from the record's one JSON line; `reason unknown` when it names none.
pause_reason() {
    local reason
    reason=$(sed -n 's/.*"reason": *"\(\([^"\\]\|\\.\)*\)".*/\1/p' "$LOOP_PAUSE" 2>/dev/null | head -1)
    printf '%s\n' "${reason:-reason unknown}"
}

#: Whether the operator paused the loop; logs `paused: <reason>` when so.
loop_paused() {
    [ -f "$LOOP_PAUSE" ] || return 1
    log "paused: $(pause_reason)"
    return 0
}
