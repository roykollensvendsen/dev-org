# shellcheck shell=bash
# The night watch's daily backup of the store (t-GH-276, issue #4451).
#
# Sourced by scripts/night-watch.sh, which defines ``log``, ``LOG`` and
# ``DEV_ORG_HOME``. The watch calls ``run_daily_backup`` at the end of every
# round and of every health call; the date marker keeps it to once a day.

#: Where the watch records the last day it backed the store up, so the daily
#: backup runs once a day and not on every round (t-GH-276).
BACKUP_LAST_RUN="${BACKUP_LAST_RUN:-$HOME/.config/dev-org/backup-last-run}"
#: The command that takes a day's backup, run from ``$DEV_ORG_HOME``; a
#: regression test can repoint it at a fake so the watch never touches a real
#: store under test. The date is a seam the same way, so a test can pin the
#: clock instead of waiting a day.
BACKUP_CMD="${BACKUP_CMD:-env -u OPENAI_API_KEY uv run dev-org backup}"
#: Run through ``bash -c`` like the backup command (issue #4451). The old
#: default, ``date -u '+%Y-%m-%d'`` run as a bare word list, reached ``date``
#: with its quotes; ``date`` refused it, and the backup was skipped silently.
BACKUP_DATE_CMD="${BACKUP_DATE_CMD:-date -u +%Y-%m-%d}"
#: The trace a missed backup day is journaled to: the loop's follow trace.
BACKUP_TRACE="${BACKUP_TRACE:-$HOME/.config/dev-org/follow.jsonl}"
#: Set once a date failure is reported, so a broken clock is said once per
#: watch process and not on every 20-second round.
_BACKUP_DATE_REPORTED=""

#: Journal a ``store.backup_missed`` event: the day has no stored backup
#: (issue #4451). The reason is one of the fixed phrases below, so it needs no
#: JSON escaping. Best effort.
_journal_backup_missed() {
    local reason="$1" at
    at=$(date -u '+%Y-%m-%dT%H:%M:%S+00:00')
    printf '{"schema": "dev-org.event.v1", "event_type": "store.backup_missed", "task_id": "", "title": "", "source": "night-watch", "occurred_at": "%s", "payload": {"reason": "%s"}}\n' \
        "$at" "$reason" >>"$BACKUP_TRACE" 2>/dev/null || true
}

#: Say once that the clock gave no date, on the log and the trace.
_report_no_date() {
    [ -n "$_BACKUP_DATE_REPORTED" ] && return 0
    _BACKUP_DATE_REPORTED=1
    log "store backup skipped: the date command gave no date"
    _journal_backup_missed "the date command gave no date"
}

#: Run the store's daily backup, at most once per calendar day (t-GH-276).
#: ``dev-org backup`` writes a dated dump under the state folder, keeps the
#: newest seven, and journals a store.backed_up event. The date marker makes
#: the once-a-day cadence idempotent: a watch restarted later the same day
#: does not run it again. A day left without a backup is logged and journaled
#: as ``store.backup_missed``, never skipped in silence (issue #4451). Return 0.
run_daily_backup() {
    local today last
    today=$(bash -c "$BACKUP_DATE_CMD" 2>/dev/null || true)
    if [ -z "$today" ]; then
        _report_no_date
        return 0
    fi
    last=$(cat "$BACKUP_LAST_RUN" 2>/dev/null || true)
    [ "$today" = "$last" ] && return 0   # this day's backup is already done
    if (cd "$DEV_ORG_HOME" && timeout 300 bash -c "$BACKUP_CMD" >>"$LOG" 2>&1); then
        log "store backup stored"
    else
        log "store backup failed (reason on the trace and this log)"
        _journal_backup_missed "the backup command failed"
    fi
    # Mark the date whether it succeeded or not, so a dead store does not
    # hammer the command every round; the failure is already logged loudly.
    mkdir -p "$(dirname "$BACKUP_LAST_RUN")"
    printf '%s\n' "$today" >"$BACKUP_LAST_RUN"
}

#: Where the watch records the last time it proved the backup restores, so the
#: check runs once a week and not on every round (issue #4284).
BACKUP_CHECK_LAST_RUN="${BACKUP_CHECK_LAST_RUN:-$HOME/.config/dev-org/backup-check-last-run}"
#: The command that proves the newest dump restores, run from ``$DEV_ORG_HOME``;
#: a test repoints it at a fake so the watch never touches a real store. It
#: journals ``store.backup_checked`` and exits non-zero on a failed or stale dump.
BACKUP_CHECK_CMD="${BACKUP_CHECK_CMD:-env -u OPENAI_API_KEY uv run dev-org backup --check}"
#: How often the check runs: once a week. A test can shrink it.
BACKUP_CHECK_INTERVAL_S="${BACKUP_CHECK_INTERVAL_S:-604800}"
#: The clock in seconds, run through ``bash -c``; a test pins it.
BACKUP_CHECK_CLOCK_CMD="${BACKUP_CHECK_CLOCK_CMD:-date +%s}"

#: Prove the newest backup restores, at most once a week (issue #4284). The
#: marker holds the moment of the last run, kept whether it passed or not, so
#: a failing check is tried again next week and not every round. Return 0.
run_weekly_backup_check() {
    local now last
    now=$(bash -c "$BACKUP_CHECK_CLOCK_CMD" 2>/dev/null || true)
    [[ "$now" =~ ^[0-9]+$ ]] || return 0
    last=$(cat "$BACKUP_CHECK_LAST_RUN" 2>/dev/null || echo 0)
    [[ "$last" =~ ^[0-9]+$ ]] || last=0
    [ $(( now - last )) -lt "$BACKUP_CHECK_INTERVAL_S" ] && return 0
    if (cd "$DEV_ORG_HOME" && timeout 900 bash -c "$BACKUP_CHECK_CMD" >>"$LOG" 2>&1); then
        log "store backup checked: the newest dump restores"
    else
        log "store backup check failed (reason on the trace and this log)"
    fi
    mkdir -p "$(dirname "$BACKUP_CHECK_LAST_RUN")"
    printf '%s\n' "$now" >"$BACKUP_CHECK_LAST_RUN"
}
