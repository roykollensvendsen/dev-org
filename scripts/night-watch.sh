#!/usr/bin/env bash
# Night watch for dev-org: keep the delivery loop alive and merge green PRs.
#
# One process, started by `nohup scripts/night-watch.sh &`, that every
# N seconds:
#   1. starts `dev-org work --loop` if it is not already running (the loop
#      dies on engine connection drops; a fresh start picks up where it left
#      off, and the lease TTL (issue #253) lets a stale lock be taken over);
#   2. keeps every open, non-draft delivery PR mergeable: a PR that is
#      behind or dirty is rebased on origin/main (never force-resolving a
#      conflict — a conflict is left as a documented blockage), then a PR
#      whose checks are all green and whose merge state is CLEAN is merged
#      with --rebase;
#   3. logs each action with a timestamp to ~/.config/dev-org/night-watch.log.
#
# The watch is the operator step of the loop handover, done mechanically:
# it uses the same `gh` and `dev-org` the operator uses, never force-merges,
# never touches a draft or partial PR (the #251 draft labels), and never
# pushes to main. When dev-org merges its own PRs behind gates (issue 15,
# band 2) this script is retired.

set -u

LOG="$HOME/.config/dev-org/night-watch.log"
INTERVAL="${NIGHT_WATCH_INTERVAL:-20}"   # seconds between rounds
LOOP_PATTERN="dev-org work --loop"
REPO="roykollensvendsen/dev-org"
DEV_ORG_HOME="/home/roy/dev-org"
WORKTREE_BASE="/tmp/opencode"            # one clone per PR, rebased there
LOG_CAP_LINES=500
#: PRs whose last rebase hit a conflict are quieted for this long, so the
#: watch does not retry the same conflicted PR every round (it cannot resolve
#: a conflict by itself; a conflict is a documented blockage for the morning).
CONFLICT_QUIET_S=1800                     # 30 minutes
CONFLICT_LIST="$HOME/.config/dev-org/night-watch-conflicts"

log() {
    printf '%s %s\n' "$(date '+%H:%M:%S')" "$*" >>"$LOG"
}

loop_running() {
    pgrep -f "$LOOP_PATTERN" >/dev/null 2>&1
}

start_loop() {
    # A fresh loop, once per round; nohup keeps it alive after the watch dies.
    (cd "$DEV_ORG_HOME" && nohup uv run dev-org work --loop --interval 60 >>"$LOG" 2>&1 &)
    log "loop started"
}

# Rebase one PR's branch on origin/main in a throwaway clone. Never
# force-resolves: on a conflict the clone is discarded and the PR stays as it
# is (a documented blockage, matching dev-org's own rebase rule).
rebase_branch() {
    local branch="$1" sha="${2:-}"
    local work="$WORKTREE_BASE/night-rebase-$branch"
    rm -rf "$work"
    if ! git clone -q -b "$branch" "git@github.com:$REPO.git" "$work" 2>>"$LOG"; then
        return 1
    fi
    (cd "$work" \
        && git fetch -q origin main \
        && if [ -n "$sha" ]; then git reset -q --hard "$sha"; fi \
        && git rebase -q origin/main 2>>"$LOG") \
        && (cd "$work" && git push -q --force-with-lease origin "$branch" 2>>"$LOG" \
            && log "rebased $branch on main")
    rc=$?
    rm -rf "$work"
    return $rc
}

merge_green_prs() {
    # Every open, non-draft PR without the partial/split labels. A PR that is
    # behind or dirty is rebased first so its checks rerun on latest main;
    # only a PR whose checks are all green and whose merge state is CLEAN is
    # merged, one at a time. A PR whose rebase fails (a conflict) is put on a
    # quiet list and not retried for CONFLICT_QUIET_S seconds, so the watch
    # does not hammer the same conflicted PR every round and fill the log.
    local now quiet_until conflict_list retry_at
    now=$(date +%s)
    for pr in $(gh pr list -R "$REPO" --state open --json number,isDraft,labels \
        --jq '.[] | select(.isDraft|not) | select([.labels[].name] | index("partial") | not) | .number'); do
        # Skip a PR whose last rebase conflict is still fresh.
        retry_at=$(grep -E "^$pr " "$CONFLICT_LIST" 2>/dev/null | head -1 | awk '{print $2}')
        if [ -n "$retry_at" ] && [ "$now" -lt "$retry_at" ]; then
            continue
        fi
        state=$(gh pr view "$pr" -R "$REPO" --json mergeStateStatus,headRefName --jq '{s:.mergeStateStatus,b:.headRefName}' 2>/dev/null)
        merge_state=$(printf '%s' "$state" | sed -n 's/.*"s": *"\([^"]*\)".*/\1/p')
        branch=$(printf '%s' "$state" | sed -n 's/.*"b": *"\([^"]*\)".*/\1/p')
        case "$merge_state" in
            BEHIND|DIRTY)
                if rebase_branch "$branch"; then
                    sed -i "/^$pr /d" "$CONFLICT_LIST" 2>/dev/null  # the conflict cleared
                else
                    quiet_until=$((now + CONFLICT_QUIET_S))
                    grep -q "^$pr " "$CONFLICT_LIST" 2>/dev/null || echo "$pr $quiet_until" >>"$CONFLICT_LIST"
                    log "PR #$pr rebase conflicted; quiet until $(date -d @"$quiet_until" '+%H:%M')"
                fi
                continue
                ;;
        esac
        if gh pr checks "$pr" -R "$REPO" >/dev/null 2>&1 \
            && [ "$merge_state" = "CLEAN" ]; then
            gh pr merge "$pr" -R "$REPO" --rebase --delete-branch >>"$LOG" 2>&1 \
                && log "merged PR #$pr"
        fi
    done
}

log "night watch up (interval ${INTERVAL}s)"
while true; do
    if ! loop_running; then
        start_loop
    fi
    merge_green_prs
    # Keep the log bounded: a long night writes a lot.
    if [ "$(wc -l <"$LOG" 2>/dev/null || echo 0)" -gt "$LOG_CAP_LINES" ]; then
        tail -n "$LOG_CAP_LINES" "$LOG" >"$LOG.tmp" && mv "$LOG.tmp" "$LOG"
    fi
    sleep "$INTERVAL"
done
