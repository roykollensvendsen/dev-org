# shellcheck shell=bash
# The night watch's hourly look at main's recorded test times (issue #4425).
#
# Sourced by scripts/night-watch.sh, which defines ``log``, ``LOG`` and
# ``DEV_ORG_HOME``. The watch calls ``refresh_test_times`` at the end of every
# round; the marker keeps it to once an hour.

#: Where the watch records when it last looked, in seconds since 1970.
DURATIONS_LAST_RUN="${DURATIONS_LAST_RUN:-$HOME/.config/dev-org/durations-last-run}"
#: How long to wait between two looks.
DURATIONS_EVERY_S="${DURATIONS_EVERY_S:-3600}"
#: The look itself, run from ``$DEV_ORG_HOME``; a test repoints it at a fake.
DURATIONS_CMD="${DURATIONS_CMD:-env -u OPENAI_API_KEY uv run python scripts/durations_upkeep.py}"

#: Refresh main's test times when a fifth of the test files have none. The
#: marker is written before the look, so one that fails or hangs is tried
#: again in an hour, never every round. Always return 0.
refresh_test_times() {
    local now last
    now=$(date +%s)
    last=$(cat "$DURATIONS_LAST_RUN" 2>/dev/null || true)
    case "$last" in '' | *[!0-9]*) last=0 ;; esac
    [ $((now - last)) -lt "$DURATIONS_EVERY_S" ] && return 0
    mkdir -p "$(dirname "$DURATIONS_LAST_RUN")"
    printf '%s\n' "$now" >"$DURATIONS_LAST_RUN"
    (cd "$DEV_ORG_HOME" && timeout 300 bash -c "$DURATIONS_CMD" >>"$LOG" 2>&1) ||
        log "test times refresh failed (reason in this log)"
    return 0
}
