# shellcheck shell=bash
# Sourced by scripts/night-watch.sh: sync the rig before restarting a loop that
# refused because its checkout was behind main (t-GH-1404).
#
# On 17 December from 16.03 to 16.21 the rig sat at f156b1ba while main was at
# 62e1b0e2. Every loop the watch started refused at once (``loop.refused``
# with reason ``stale_checkout``) and the watch started another one 20 s
# later: 52 refusals and no sync, while the disk was nearly full and the
# blockage notice kept the round's ``advance_rig`` from moving the rig.
#
# ``stale_sync_before_start`` runs just before the watch starts a fresh loop.
# When the loop's last event is a stale-checkout refusal it fast-forwards the
# rig first, even under a blockage notice (a refusing loop does no delivery
# work, so nothing is in flight). When the fast-forward cannot run it returns
# non-zero so the watch does not restart, and writes one blockage notice that
# names both causes. Every sync made or skipped is logged with its reason.
# Uses the watch's ``log``, ``pin_target``, ``LOOP_EVENTS``, ``DEV_ORG_HOME``
# and ``BLOCKED_FILE``.

#: Present while the stale-checkout blockage has been written, so it is
#: written once rather than every round; removed when the rig moves on.
STALE_SYNC_MARKER="${STALE_SYNC_MARKER:-$HOME/.config/dev-org/stale-sync-blocked}"

#: The refused commit when the loop's last event is a stale-checkout refusal,
#: else nothing. Returns 0 either way.
stale_refused_head() {
    local last
    last=$(tail -n 1 "$LOOP_EVENTS" 2>/dev/null || true)
    case "$last" in
        *'"loop.refused"'*'"stale_checkout"'*) ;;
        *) return 0 ;;
    esac
    printf '%s' "$last" | sed -n 's/.*"head": *"\([0-9a-f]*\)".*/\1/p'
    return 0
}

#: Free space where the rig lives, in whole gigabytes (a test pins it).
stale_sync_disk_free_gb() {
    if [ -n "${STALE_SYNC_DISK_FREE_GB:-}" ]; then
        printf '%s' "$STALE_SYNC_DISK_FREE_GB"
        return 0
    fi
    df -PB1 "$DEV_ORG_HOME" 2>/dev/null | awk 'END{printf "%d", $4/1073741824}'
}

#: Fast-forward the rig to its target; prints why when it cannot, returns 1.
stale_fast_forward() {
    local err target
    err=$(cd "$DEV_ORG_HOME" && git fetch -q origin main 2>&1) \
        || { printf 'fetch of origin main failed: %s' "$(printf '%s' "$err" | tail -1)"; return 1; }
    if [ -n "$(git -C "$DEV_ORG_HOME" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
        printf 'the rig has uncommitted changes'
        return 1
    fi
    target=$(pin_target)
    if [ "$(git -C "$DEV_ORG_HOME" rev-parse HEAD 2>/dev/null)" = "$(git -C "$DEV_ORG_HOME" rev-parse "$target" 2>/dev/null)" ]; then
        printf 'the rig is already at its target %s, so there is nothing to fast-forward' "$target"
        return 1
    fi
    err=$(cd "$DEV_ORG_HOME" && git merge -q --ff-only "$target" 2>&1) \
        || { printf 'fast-forward to %s failed: %s' "$target" "$(printf '%s' "$err" | tail -1)"; return 1; }
    return 0
}

#: Write the one blockage notice naming the stale checkout and why the sync
#: could not run; appended to an existing notice, written once.
stale_sync_block() {
    local refused="$1" why="$2"
    [ -f "$STALE_SYNC_MARKER" ] && return 0
    mkdir -p "$(dirname "$BLOCKED_FILE")" "$(dirname "$STALE_SYNC_MARKER")"
    {
        printf '\n## Loop refuses a stale checkout and the rig cannot be synced\n\n'
        printf -- '- Cause 1: the delivery loop refused to start (stale_checkout): the rig is at %s, behind main.\n' "$refused"
        printf -- '- Cause 2: the watch could not fast-forward the rig: %s (disk free: %s GB).\n' "$why" "$(stale_sync_disk_free_gb)"
        printf -- '- The watch stops restarting the loop until the rig moves. Resume: fix the cause, then `git -C %s merge --ff-only origin/main`.\n' "$DEV_ORG_HOME"
    } >>"$BLOCKED_FILE"
    printf '%s\n' "$refused" >"$STALE_SYNC_MARKER"
    log "blockage written: loop refused stale_checkout at $refused and the rig sync failed ($why)"
}

#: Before a fresh loop: 0 to start it, 1 to hold off this round.
stale_sync_before_start() {
    local refused head why
    refused=$(stale_refused_head)
    [ -n "$refused" ] || return 0
    head=$(git -C "$DEV_ORG_HOME" rev-parse HEAD 2>/dev/null || true)
    case "$head" in
        "$refused"*) ;;
        *)
            log "rig sync skipped: the rig moved from $refused to ${head:0:8} since the stale_checkout refusal"
            rm -f "$STALE_SYNC_MARKER" "$STALE_SYNC_HOLD"
            return 0
            ;;
    esac
    if why=$(stale_fast_forward); then
        log "rig synced after stale_checkout refusal: $refused -> $(git -C "$DEV_ORG_HOME" rev-parse --short=8 HEAD)"
        rm -f "$STALE_SYNC_MARKER" "$STALE_SYNC_HOLD"
        return 0
    fi
    log "rig sync skipped after stale_checkout refusal: $why; not restarting the loop"
    stale_sync_block "$refused" "$why"
    stale_sync_hold_over && return 0
    return 1
}

#: How long a rig that cannot be synced holds the next start (issue #1790).
STALE_SYNC_HOLD_S="${STALE_SYNC_HOLD_S:-600}"
#: Holds the time the current hold began; removed when a start is let through.
STALE_SYNC_HOLD="${STALE_SYNC_HOLD:-$HOME/.config/dev-org/stale-sync-hold}"

#: 0 once a failed sync has held the start for STALE_SYNC_HOLD_S, so the loop
#: is tried again at most every ten minutes and never in a tight cycle.
stale_sync_hold_over() {
    local began now
    now=$(date +%s)
    began=$(cat "$STALE_SYNC_HOLD" 2>/dev/null || true)
    if [ -z "$began" ]; then
        mkdir -p "$(dirname "$STALE_SYNC_HOLD")"
        printf '%s\n' "$now" >"$STALE_SYNC_HOLD"
        log "stale_checkout: holding the next loop start for ${STALE_SYNC_HOLD_S}s"
        return 1
    fi
    [ $((now - began)) -ge "$STALE_SYNC_HOLD_S" ] || return 1
    rm -f "$STALE_SYNC_HOLD"
    log "stale_checkout: ${STALE_SYNC_HOLD_S}s hold over; trying the loop again"
    return 0
}
