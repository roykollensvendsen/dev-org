#!/usr/bin/env bash
# Detect a dev-org blockage and write a clear operator notice.
#
# The delivery loop grinds when a delivery aborts (disk full, engine death):
# the aborted local worktree keeps the branch dirty, GitHub does not know
# about it, and every retry refuses "has uncommitted work from an aborted
# delivery" — result:1 forever, burning money without progress (Dec 2026).
# The delivery path itself now heals that (t-GH-524): when an attempt ends
# without a completed PR it preserves its own uncommitted work as a stash in
# the shared repository and removes its worktree, so an ended attempt leaves
# no dirty tree here. A dirty worktree this check still finds is therefore a
# run that died hard (a kill/power cut) before it could heal itself — a live
# session's mid-edit tree is not one of them (see the pgrep guard below).
# This script reads the same state the loop and the watch see (LOOP_EVENTS,
# the delivery worktrees, the disk) and either writes/updates a BLOCKED
# notice with the exact resume commands (exit 1) or removes a stale notice
# (exit 0). The night watch, the 30-minute health cron, the morning report,
# and the regression tests all call this one entry point, so the detection
# and the operator message cannot drift apart.
#
# Every path is overridable through environment variables so a test can run
# it against throwaway directories without touching the live rig.
set -u

LOG="${NIGHT_WATCH_LOG:-$HOME/.config/dev-org/night-watch.log}"
BLOCKED_FILE="${BLOCKED_FILE:-$HOME/.config/dev-org/BLOCKED.md}"
LOOP_EVENTS="${LOOP_EVENTS:-$HOME/.config/dev-org/follow.jsonl}"
WORKTREES="${WORKTREES:-${DEVORG_WORKTREES_ROOT:-$HOME/.local/state/dev-org/work}}"
DEV_ORG_HOME="${BLOCKED_DEV_ORG_HOME:-/home/roy/dev-org-natt}"
DISK_DIR="${BLOCKED_DISK_DIR:-/home}"
DISK_FREE_GB="${BLOCKED_DISK_FREE_GB:-5}"
#: Test hook: when set, this many free bytes is used instead of asking df.
DISK_FREE_BYTES="${BLOCKED_DISK_FREE_BYTES:-}"
#: How many consecutive recent deliveries, all failing, before it is a grind
#: rather than a normal mixed stream.
GRIND_WINDOW="${GRIND_WINDOW:-30}"
#: Test hook: issue tags a live delivery session is known to hold, whitespace-
#: separated and each tagged exactly as the worktrees name it (e.g. "t-GH-383").
#: Setting it (to any value, including empty) fixes the live-set, so a test
#: decides deterministically whether a dirty worktree is an in-flight delivery
#: or an aborted one, regardless of what else runs on the machine (t-GH-836).
#: Unset, the machine's own processes are scanned as production expects.
LIVE_ISSUE_TAGS="${LIVE_ISSUE_TAGS:-}"

log() {
    printf '%s %s\n' "$(date '+%H:%M:%S')" "blockage-check: $*" >>"$LOG"
}

write_blocked() {
    local reason="$1" how="$2" now_iso
    now_iso=$(date '+%d.%m %H:%M %Z')
    {
        printf '# DEV-ORG BLOCKED — %s\n\n' "$now_iso"
        printf 'The delivery loop is not making progress and has stopped grinding.\n\n'
        printf '## Why\n\n%s\n\n' "$reason"
        printf '## What to do\n\n%s\n\n' "$how"
        printf '## Resume (after fixing the cause)\n\n'
        printf '    bash %s/scripts/night-rescue.sh\n' "$DEV_ORG_HOME"
        printf '    cd %s && env -u OPENAI_API_KEY nohup bash scripts/night-watch.sh >/dev/null 2>&1 &\n' "$DEV_ORG_HOME"
    } >"$BLOCKED_FILE"
    log "!!! BLOCKED: $reason (see $BLOCKED_FILE)"
}

clear_blocked() {
    if [ -f "$BLOCKED_FILE" ]; then
        rm -f "$BLOCKED_FILE"
        log "blockage cleared; resumed normal running"
    fi
}

disk_free_bytes() {
    # The test hook wins when set so a test can pin "disk full" exactly.
    if [ -n "$DISK_FREE_BYTES" ]; then
        echo "$DISK_FREE_BYTES"
        return
    fi
    df -PB1 "$DISK_DIR" 2>/dev/null | awk 'END{print $4}'
}

check() {
    # Returns 0 (nothing wrong) or 1 (blockage written).
    local why="" how="" has=false
    local free_bytes avail_gb
    free_bytes=$(disk_free_bytes)
    avail_gb=$(( ${free_bytes:-0} / 1024 / 1024 / 1024 ))
    if [ "${avail_gb:-0}" -lt "$DISK_FREE_GB" ]; then
        has=true
        why="${why:-Disk is nearly full} ($avail_gb GB free on $DISK_DIR; free some space so deliveries can write)"
        how="Free disk space on $DISK_DIR (delete large files / clear caches), then run the resume command."
    fi

    local aborted_count
    aborted_count=0
    if [ -d "$WORKTREES" ]; then
        for wt in "$WORKTREES"/devorg-t-*-fix; do
            [ -d "$wt" ] || continue
            if [ -n "$(git -C "$wt" status --porcelain 2>/dev/null)" ]; then
                # A dirty worktree is an *aborted* delivery only when no live
                # session holds it: an in-flight delivery keeps a follow/tmux
                # process naming its issue, and its mid-edit tree is normal
                # work, not a blockage.
                name=$(basename "$wt")            # devorg-t-GH-383-fix
                issue_tag="${name%-fix}"          # devorg-t-GH-383
                live_issue="${issue_tag#devorg-}"  # t-GH-383
                if [ "${LIVE_ISSUE_TAGS+x}" = x ]; then
                    # A test pins the live-set; its value (even empty) is the
                    # whole truth. The worktree is aborted when its issue is not
                    # among the tags a live session holds.
                    live_session=0
                    for tag in $LIVE_ISSUE_TAGS; do
                        [ "$tag" = "$live_issue" ] && live_session=1
                    done
                    [ "$live_session" = 0 ] && aborted_count=$((aborted_count + 1))
                else
                    # Match the whole issue number: "t-GH-7" must not match a
                    # live session of t-GH-754.
                    if ! pgrep -f "t-${issue_tag#devorg-t-}([^0-9]|$)" >/dev/null 2>&1; then
                        aborted_count=$((aborted_count + 1))
                    fi
                fi
            fi
        done
    fi
    if [ "$aborted_count" -gt 0 ]; then
        has=true
        why="${why:+$why; }Aborted delivery branches found ($aborted_count worktrees with uncommitted work under $WORKTREES)"
        # The delivery heals its own aborts (t-GH-524): an ended attempt stashes
        # its uncommitted work into the shared repository and removes the tree,
        # so a tree that is still dirty here is a run that died hard (kill/power
        # cut) before it could heal itself. Its work is still in that tree; the
        # recovery stashes it (never discards), then removes the tree — while a
        # self-healed abort's work sits in the shared repo's stash, named by the
        # issue, for whoever wants it back.
        how="${how:+$how; }A delivery died mid-edit before it could heal itself. Preserve its work, then remove the dead tree: git -C <worktree> stash push -u, then git worktree remove <branch>. (Aborts dev-org did heal are already stashed in the shared repository, named by the issue; find them with 'git stash list'.)"
    fi

    local total fails
    total=$(grep -c '"loop.delivered"' "$LOOP_EVENTS" 2>/dev/null || echo 0)
    if [ "$total" -ge "$GRIND_WINDOW" ]; then
        fails=$(tail -n 2000 "$LOOP_EVENTS" 2>/dev/null \
            | grep '"loop.delivered"' | tail -"$GRIND_WINDOW" \
            | grep -c '"result": "1"')
        if [ -n "$fails" ] && [ "$fails" -ge "$GRIND_WINDOW" ]; then
            has=true
            why="${why:+$why; }Grinding: the last $GRIND_WINDOW deliveries all returned result:1 (no progress)"
            how="${how:+$how; }Stop, diagnose why deliveries fail (read the tail of $LOG), fix the cause, then run the resume command."
        fi
    fi

    if [ "$has" = true ]; then
        write_blocked "$why" "$how"
        return 1
    fi
    clear_blocked
    return 0
}

check