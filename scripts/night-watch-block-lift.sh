# shellcheck shell=bash
# Sourced by scripts/night-watch.sh: lift a blockage notice whose cause the
# watch can measure again, once the measure is back above its limit (issue #1790).
#
# On 19 December at 06.01 the blockage check wrote BLOCKED.md because the disk
# had 4 GB free. By 06.30 it had 11 GB free, but the notice stayed, the rig was
# never advanced, and nothing was delivered until the supervisor moved it by
# hand. ``lift_measured_block`` runs once per watch round: when the notice
# names only a measurable cause (a nearly full disk) and that measure is above
# its limit for two rounds in a row, the notice is moved aside to
# ``BLOCKED-<cause>-<time>.md`` and "block lifted" is logged. A notice that also
# names a cause the watch cannot measure (aborted work, grinding) is left alone.
# Uses the watch's ``log`` and ``BLOCKED_FILE``.

#: Where the disk is measured and its limit, the same as the blockage check's.
BLOCK_LIFT_DISK_DIR="${BLOCKED_DISK_DIR:-/home}"
BLOCK_LIFT_DISK_FREE_GB="${BLOCKED_DISK_FREE_GB:-5}"
#: How many good measures in a row before the notice is lifted.
BLOCK_LIFT_AFTER="${BLOCK_LIFT_AFTER:-2}"
#: Counts the good measures in a row; removed when a measure is bad.
BLOCK_LIFT_STREAK="${BLOCK_LIFT_STREAK:-$HOME/.config/dev-org/block-lift-streak}"

#: The measurable cause the notice names, or nothing when it names another.
block_lift_cause() {
    grep -q 'Disk is nearly full' "$BLOCKED_FILE" 2>/dev/null || return 0
    grep -qE 'Aborted delivery branches|Grinding:|gh did not answer|gh-hang' "$BLOCKED_FILE" 2>/dev/null && return 0
    printf 'disk'
}

#: Free space in whole gigabytes where the blockage check measures it.
block_lift_disk_free_gb() {
    df -PB1 "$BLOCK_LIFT_DISK_DIR" 2>/dev/null | awk 'END{printf "%d", $4/1073741824}'
}

#: One round: count a good measure, and lift the notice on the second one.
lift_measured_block() {
    [ -f "$BLOCKED_FILE" ] || { rm -f "$BLOCK_LIFT_STREAK"; return 0; }
    local cause free streak aside
    cause=$(block_lift_cause)
    [ -n "$cause" ] || { rm -f "$BLOCK_LIFT_STREAK"; return 0; }
    free=$(block_lift_disk_free_gb)
    if [ -z "$free" ] || [ "$free" -lt "$BLOCK_LIFT_DISK_FREE_GB" ]; then
        rm -f "$BLOCK_LIFT_STREAK"
        return 0
    fi
    streak=$(( $(cat "$BLOCK_LIFT_STREAK" 2>/dev/null || echo 0) + 1 ))
    if [ "$streak" -lt "$BLOCK_LIFT_AFTER" ]; then
        mkdir -p "$(dirname "$BLOCK_LIFT_STREAK")"
        printf '%s\n' "$streak" >"$BLOCK_LIFT_STREAK"
        return 0
    fi
    aside="$(dirname "$BLOCKED_FILE")/BLOCKED-$cause-$(date '+%Y%m%dT%H%M%S').md"
    mv "$BLOCKED_FILE" "$aside" && rm -f "$BLOCK_LIFT_STREAK" \
        && log "block lifted: $cause back above its limit ($free GB free on $BLOCK_LIFT_DISK_DIR) for $streak checks; notice moved to $aside"
    return 0
}
