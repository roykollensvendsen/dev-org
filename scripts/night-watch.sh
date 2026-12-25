#!/usr/bin/env bash
# Night watch for dev-org (compatibility layer, t-GH-462).
#
# Retired as the merger: the loop itself now runs the merge pass each round
# (the BoardLoop's ``merge_pass`` step), so the watch no longer owns merging
# green PRs or the blockage check — the loop covers both. This script remains
# as a thin compatibility layer for the parts the loop does not cover: keeping
# the delivery loop alive (loop-health, stuck restart) and self-healing a hung
# gh through the keyring. Its merge functions are kept so the regression tests
# that source them stay green, but nothing here merges.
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
# The merge pass heartbeats itself (issue #580): after every pass the watch
# writes a timestamp (plus the longest bounded child call) into
# ~/.config/dev-org/night-watch-heartbeat, and a pass silent for more than the
# bound while not blocked with open non-draft PRs is a fault the watch
# restarts on — logging it loudly to night-watch.log and the self-heal report
# the morning scan reads. Every per-cycle child call (blockage check, PR
# scans, rebases) runs under a bounded timeout so a hung child cannot stall
# the cycle silently; the heartbeat names the longest call, and `dev-org
# health` reads the same file to answer "when did the merge pass last run?"
#
# The watch is the operator step of the loop handover, done mechanically:
# it uses the same `gh` and `dev-org` the operator uses, never force-merges,
# never touches a draft or partial PR (the #251 draft labels), and never
# pushes to main. A partial delivery no longer needs a manual release: its
# work is tagged on origin, its draft closed, and its issue re-picked
# automatically (t-GH-488, BH3), and the merge gate holds the release as the
# backstop. The backstop applies a stale bound (t-GH-829,
# DEV_ORG_STALE_DRAFT_AFTER_S, 24 h by default) so it releases only a partial
# draft with no advancement past it; a live or ready draft is left for its own
# delivery or un-draft/merge flow. A draft whose issue is already closed is
# not partial work but a dead hold: the loop's merge pass closes it and
# deletes its branch at any age, with no tag (issue #830). When dev-org merges its own PRs behind
# gates (issue 15, band 2) this script is retired.

set -u

#: Rig-local overrides (the rig's checkout, where PRs are cloned) live outside
#: the repository, so updating the rig never drops them: each variable in this
#: file wins over the defaults below. The watch reads it here once, for itself;
#: each loop it starts reads it again (read_loop_env, issue #3083).
if [ -f "${NIGHT_WATCH_ENV:-$HOME/.config/dev-org/night-watch.env}" ]; then
    set -a
    . "${NIGHT_WATCH_ENV:-$HOME/.config/dev-org/night-watch.env}"
    set +a
fi

LOG="${NIGHT_WATCH_LOG:-$HOME/.config/dev-org/night-watch.log}"
INTERVAL="${NIGHT_WATCH_INTERVAL:-20}"   # seconds between rounds
LOOP_PATTERN="dev-org work --loop"
REPO="roykollensvendsen/dev-org"
#: Where the rig runs from, and where each PR is cloned for a rebase. Both
#: follow night-watch.env (read above) so a rig in its own checkout never
#: measures or restarts the loop from the operator's working copy.
DEV_ORG_HOME="${DEV_ORG_HOME:-/home/roy/dev-org}"
WORKTREE_BASE="${WORKTREE_BASE:-/tmp/opencode}"   # one clone per PR, rebased there
#: The operator's config folder (DEL-R28), where the delivery pin lives. It
#: resolves the same way the loop's ``forms.config_dir()`` does; the watch reads
#: it in bash so it and the loop agree on which dev-org commit the deliveries
#: run (t-GH-852). The pin file itself is a bare commit SHA, one line.
CONFIG_DIR_D="${CONFIG_DIR_D:-$HOME/.config/dev-org}"
PIN_FILE="${PIN_FILE:-$CONFIG_DIR_D/pin}"
#: Where the watch records the newest ``main`` a trial delivery has already run
#: on, so a failed trial is not burnt through again in a tight loop (t-GH-852,
#: ADR-DEV-034): a failed trial keeps the old pin and is retried only when
#: ``main`` moves to a commit that is not this one.
PIN_TRIED_FILE="${PIN_TRIED_FILE:-$CONFIG_DIR_D/pin-tried}"
#: The origin rebase_branch clones and pushes the PR branch to. Overridable so
#: the regression tests run the exact rebase against a throwaway local repo
#: instead of the live GitHub remote (issue #598).
REBASE_ORIGIN="${REBASE_ORIGIN:-git@github.com:$REPO.git}"
LOG_CAP_LINES=500
#: PRs whose last rebase hit a conflict are quieted for this long, so the
#: watch does not retry the same conflicted PR every round (it cannot resolve
#: a conflict by itself; a conflict is a documented blockage for the morning).
CONFLICT_QUIET_S=1800                     # 30 minutes
FRESH_CONFLICT_QUIET_S=300                # 5 minutes: a PR whose delivery just finished
                                          # gets a short retry window, not a half-hour
                                          # freeze (Dec 2026: #546, fresh 20:51 → 22:39)
CONFLICT_LIST="$HOME/.config/dev-org/night-watch-conflicts"

#: How long ``gh`` may take to answer the bounded liveness probe before the
#: watch treats it as hung. The probe is one cheap call (``gh auth status``);
#: every GH read and the loop's board fetch go through the same reachability,
#: so a hang here means the night would otherwise stop silently (Dec 2026: a
#: dead keyring left every ``gh`` call hanging and no check said so). The bound
#: is the contract (BC2): a hang is logged and reported, never absorbed.
GH_PROBE_TIMEOUT_S="${GH_PROBE_TIMEOUT_S:-10}"
#: A source of truth for gh credentials to self-heal from when the token lives
#: in a dead keyring: ``~/.git-credentials`` (``https://oauth2:TOKEN@github.com``,
#: the modern form, or ``oauth:<TOKEN>`` in the ssh-style form).
GIT_CREDENTIALS="${GIT_CREDENTIALS:-$HOME/.git-credentials}"
#: The gh hosts config the self-heal writes ``oauth_token`` into.
GH_HOSTS_YML="${GH_HOSTS_YML:-$HOME/.config/gh/hosts.yml}"
#: Where the watch records every self-heal action so the morning scan and the
#: health screen read the same structured history (BL5). One JSON object per
#: line: ``{"ts": ..., "class": ..., "action": ..., "detail": ...}``.
SELF_HEAL_REPORT="${SELF_HEAL_REPORT:-$HOME/.config/dev-org/self-heal.jsonl}"

#: The merge pass has its own heartbeat and stuck-kill tripwire, the mirror of
#: the loop's (issue #580). Every round that completes a merge pass writes a
#: timestamp plus the longest bounded child call into this one file (one field
#: per line, like ``loop-code-state``), so a watch that is alive yet *silent*
#: (its merge pass never runs — a PR sits behind with green checks and nobody
#: notices) is always visible: the health view and the tilsyn read the same
#: file for "when did the watch's merge pass last run?".
MERGE_PASS_HEARTBEAT="${MERGE_PASS_HEARTBEAT:-$HOME/.config/dev-org/night-watch-heartbeat}"
#: How long the merge pass may go without a heartbeat before it is a fault —
#: but only while the org is not BLOCKED and there are open non-draft PRs to
#: merge. The Dec 09 merge pass sat silent 15:42–19:52 with PR #577 behind;
#: a quarter-hour later than that is well past a real pause.
MERGE_SILENT_AFTER_S="${MERGE_SILENT_AFTER_S:-900}"
#: The bound on each per-cycle child call (blockage check, PR scan, rebase) in
#: the heartbeat state, so a hung child cannot stall the cycle silently (Dec
#: 2026: a hung night-blockage.sh child stalled the watch's cycle for hours
#: while the loop was dead). A call that hits the bound is logged, never
#: absorbed wholesale; the next round retries it fresh.
MERGE_CALL_TIMEOUT_S="${MERGE_CALL_TIMEOUT_S:-60}"
#: The bare watch invocation (no ``--health``) the self-restart matches, so a
#: wedged merge pass restarts *this* script and never a delivery loop.
NIGHT_WATCH_PATTERN="${NIGHT_WATCH_PATTERN:-^bash [^ ]*scripts/night-watch\.sh$}"
#: The directory this script lives in, resolved so the CHANGELOG union-merge
#: driver (scripts/night-changelog-merge.sh, issue #598) is found no matter
#: the working directory the cron or operator launched the watch from.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

#: This process's own pid as the dedup sees it. `$$` wrapped so a regression
#: test can pin which generation's point of view it is simulating (issue #601).
WATCH_PID="${WATCH_PID:-$$}"

#: The absolute path of this running script (resolved once at start) and the
#: inode it had when it loaded, so the watch can tell when a rig sync or deploy
#: replaced its own file under it (issue #601). The inode is captured once at
#: start; ``re_exec_if_replaced`` compares each cycle and ``exec``s a fresh copy
#: when it changed. A test overrides both directly.
WATCH_SCRIPT_PATH="${WATCH_SCRIPT_PATH:-$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")}"
WATCH_FILE_INODE="${WATCH_FILE_INODE:-$(stat -c %i "$WATCH_SCRIPT_PATH" 2>/dev/null || echo 0)}"

log() {
    printf '%s %s\n' "$(date '+%H:%M:%S')" "$*" >>"$LOG"
}

#: Keep the log bounded (LOG_CAP_LINES) without breaking the writers that have
#: it open (t-GH-791). The delivery loop's stdout and stderr are *this* log, so
#: a trim that renamed a fresh file over the old one (``tail`` to a tmp then
#: ``mv``) swapped the inode: the loop kept writing to the now-unnamed deleted
#: inode, and from the first trim on everything the loop printed itself -- why a
#: delivery ended, with result 1 -- was lost (13 December at 13:21 CET
#: /proc/<loop pid>/fd/1 and fd/2 pointed at ``night-watch.log (deleted)`` and
#: the supervising session could not read why #754 and #284 ended with result 1;
#: event-logging of the reason is #772). The fix trims in place: the tail is
#: staged in a temp file, then written back through the *same* inode
#: (``cat > "$LOG"`` truncates the open file and rewrites the kept lines), so a
#: process already writing to the log goes on writing to the file the operator
#: reads. Returns 0.
trim_log() {
    [ -f "$LOG" ] || return 0
    if [ "$(wc -l <"$LOG" 2>/dev/null || echo 0)" -gt "$LOG_CAP_LINES" ]; then
        tail -n "$LOG_CAP_LINES" "$LOG" >"$LOG.tmp" \
            && cat "$LOG.tmp" >"$LOG" \
            && rm -f "$LOG.tmp"
    fi
}

# ---------------------------------------------------------------------------
# Generation dedup (issue #601): one cycler, no do_wait parents
# ---------------------------------------------------------------------------
# The cron relaunches this watch every half hour, but an older generation that
# started the loop and now sits in do_wait holding it as a parent never dies on
# its own — observed as three watch processes at once (2026-12-10, 07:47),
# duplicate merge passes and racing stuck-kills. The fix makes exactly one
# *cycler* run the supervisory cycle; a generation that is not the cycler — the
# do_wait parents — recognises it is retired and exits. The cycler is the
# youngest generation: the one the cron or rescue most recently launched is the
# one that actually runs the cycle, while the older ones only hold the loop. The
# rescue (scripts/night-rescue.sh) keeps the same invariant, so the two cannot
# drift, and the regression test drives both through the same fake generation
# set. Only the cycler ever reaches the cycle's loop check and merge pass, so a
# restart never kills the loop (it is a separate process, never matched here)
# and a PR is never processed by two watches at once.
live_watch_pids() {
    # The main supervisory loop only: ``--health`` one-shot calls never count
    # themselves or are counted as a generation. A pgrep in a command
    # substitution runs from a bash subshell that inherits this script's own
    # command line, so the substitution would find itself and its parent and
    # pick the subshell as the "cycler" (issue #601, 2026-12-12: every watch
    # start retired itself exactly this way, at any nesting depth). Capture
    # the pid set through a temp file so no pgrep-shaped subshell exists at
    # scan time, and keep this process's own pid in the set so it can win the
    # election (issue #744): dropping self let any older do_wait parent win
    # and a fresh watch retire itself, so no generation ever ran the cycle.
    # Of the matching processes only our own descendants are dropped — a
    # pgrep-shaped subshell, which inherits our command line, would otherwise
    # be elected as the newest pid; a real other generation has a different
    # ancestor.
    local self=$$ me p tmp here
    tmp="${TMPDIR:-/tmp}/devorg-nw.$$.$RANDOM"
    here=$(pwd -P)
    pgrep -f "$NIGHT_WATCH_PATTERN" 2>/dev/null > "$tmp"
    while IFS= read -r me; do
        [ -z "$me" ] && continue
        # Only a process running in this watch's own folder is a generation
        # (t-GH-1081): the test suite runs copies of this script elsewhere, and
        # a copy with a newer pid once won the election and retired the watch.
        [ "$me" = "$self" ] || [ "$(readlink "/proc/$me/cwd" 2>/dev/null)" = "$here" ] || continue
        [ "$me" = "$self" ] || {
            p=$me
            while [ -n "$p" ] && [ "$p" != 1 ] && [ "$p" != "$self" ]; do
                p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
            done
            [ "$p" = "$self" ] && continue   # a pgrep-shaped subshell of ours: not a generation
        }
        printf '%s\n' "$me"
    done < "$tmp"
    rm -f "$tmp"
}

#: The cycler among a set of watch pids: the newest generation (highest pid,
#: which the cron/rescue starts last). Newline- or space-separated input; prints
#: one pid, empty when given none. Pure so a test can pin a fake generation set.
select_cycler() {
    printf '%s\n' "$@" | sort -n | tail -1
}

#: The pid of the current cycler, empty when no bare watch is running.
the_cycler_pid() {
    select_cycler $(live_watch_pids)
}

#: Whether this process is the cycler (issue #601). `$$` behind WATCH_PID so the
#: dedup that runs in tests can simulate a non-cycler (do_wait) generation.
i_am_cycler() {
    [ "$(the_cycler_pid)" = "$WATCH_PID" ]
}

#: Dedupe the watch's own generations (issue #601): exactly one process runs the
#: supervisory cycle. If this process is not the cycler it is a duplicate — a
#: generation that only holds the loop as a do_wait parent — so it recognises it
#: is retired and exits cleanly (the loop is a separate process and is never
#: touched). If this process IS the cycler, the other live generations are
#: retired with SIGTERM, so a wedged do_wait parent that never returns to its own
#: loop cannot leave a second process behind. Called at startup and at the top of
#: every cycle before the loop check or merge pass, so only the cycler ever
#: rebases or merges and a restart never double-processes a PR.
dedupe_watch() {
    # Operator emergency override (night of 2026-12-12): while the dedupe bug
    # below retired every generation, a watch could be started with
    # NIGHT_WATCH_NO_DEDUPE=1 to skip election entirely. Kept so an operator
    # can always stand a watch up without touching the loop (issue #601).
    [ "${NIGHT_WATCH_NO_DEDUPE:-0}" = "1" ] && return 0
    local cyl p
    cyl=$(the_cycler_pid)
    [ -n "$cyl" ] || return 0            # a pgrep scan found no generation at all: run alone
    if [ "$cyl" != "$WATCH_PID" ]; then
        log "not the cycler (cycler is pid $cyl); retiring this duplicate generation"
        WATCH_EXIT_REASON="retired as a duplicate generation"; exit 0   # an older do_wait parent wins
    fi
    for p in $(live_watch_pids); do
        [ "$p" = "$WATCH_PID" ] && continue
        kill "$p" 2>/dev/null            # retire an older generation; never the loop
        log "retired duplicate watch generation pid $p"
    done
}

#: Re-exec this script when its own file changed on disk (issue #601): a rig
#: sync or deploy replaces night-watch.sh under a running watch, and bash reads
#: the script line-by-line, so a running watch would silently start reading the
#: *new* file's body mid-cycle (2026-12-10: a watch alive since 10:18 read a
#: replaced night-watch.sh and stopped starting loops while logging corrupted
#: ghost ids). `exec` reloads the whole script fresh from disk, so a running
#: watch never keeps reading a changed file line-by-line; a fresh `bash` reads
#: the new content end to end. WATCH_FILE_INODE is captured once at start; an
#: empty value (a test) baselines on first call instead.
re_exec_if_replaced() {
    local inode resolved
    resolved=$(readlink -f "${WATCH_SCRIPT_PATH:-$0}" 2>/dev/null || printf '%s' "$0")
    [ -n "$resolved" ] && [ -f "$resolved" ] || return 0
    inode=$(stat -c %i "$resolved" 2>/dev/null) || return 0
    if [ -z "${WATCH_FILE_INODE:-}" ]; then
        WATCH_FILE_INODE=$inode          # no baseline yet: the fresh copy we read
        return 0
    fi
    [ "$inode" = "$WATCH_FILE_INODE" ] && return 0   # unchanged: keep running
    log "script file $resolved replaced on disk; re-execing a fresh copy"
    WATCH_FILE_INODE=$inode
    # A plain `exec bash` (no env prefix): the re-executed generation must keep
    # the exact command line NIGHT_WATCH_PATTERN matches, or dedupe would not
    # see it as a generation and a second watch could start beside it. The
    # OPENAI_API_KEY-stripped environment is inherited from this process.
    exec bash "$resolved" >>"$LOG" 2>&1
}

#: Graceful restart on code advance (operator decision 2026-12-09): the loop
#: runs the code it loaded when it started, so a merged mechanism stays inert
#: in a long-lived loop. When the rig's git HEAD advances past the code the
#: running loop was started with, this requests a graceful stop (`dev-org
#: interrupt`): the active delivery finishes at its cycle boundary, the loop
#: exits, and the normal start path launches a fresh loop on the new code.
#: Never restarts mid-delivery (the interrupt is boundary-graceful), at most
#: once per RESTART_MIN_PERIOD, and never while the org is BLOCKED. The state
#: file (``started=``/``requested=``/``asked_at=``, one field per line)
#: survives watch restarts, so a pending restart is not lost when the cron
#: relaunches this script.
RESTART_MIN_PERIOD="${RESTART_MIN_PERIOD:-1800}"        # 30 minutes at most
#: The path prefix/tail under which a merged change needs a loop restart
#: (DEL-R58): the program's own source (src/), its dependencies
#: (pyproject.toml, uv.lock), or the scripts the loop calls (scripts/). A
#: change to only the specification, documentation, tests or CI leaves the
#: running loop alone, because the loop runs the code it loaded at start and
#: none of those paths is executed by it. One regex, so the regression test
#: and the script can never drift.
RESTART_PATHS_REGEX='^(src/|scripts/|pyproject\.toml$|uv\.lock$)'
#: The trigger in a merged commit body that asks for a loop restart even when
#: no executed path changed (DEL-R58): an explicit ``Restart: yes`` trailer
#: (``true``/``1`` also accepted). A squash-merged pull request carries its
#: description into the commit it becomes, so the watch reads the merged
#: bodies in the range to honour a body that asks for one. The trailer is an
#: explicit ask, so a nearby mention of the word "restart" (say, "no restart
#: needed") is never mistaken for a request.
RESTART_ASK_REGEX='^restart[[:space:]]*:[[:space:]]*(yes|true|1)[[:space:]]*$'
#: The bound on one merged-PR read (DEL-R58): reading the merged pull
#: requests whose bodies the watch honours is one bounded ``gh`` call per new
#: judged advance, so a slow or hung gh cannot stall a round; a read that
#: fails is a miss, never a false restart.
MERGED_PR_TIMEOUT_S="${MERGED_PR_TIMEOUT_S:-30}"
#: How long the code-advance restart waits for a running loop to honour the
#: graceful interrupt before the loop is treated as refusing it (issue #597).
#: A refusing loop does no delivery work, so killing it is safe — but only
#: when no engine session is live: a live session always extends the wait
#: (the bound is measured from the loop's own trace activity, never from a
#: stale session). A loop that runs past this bound with no live session is
#: killed and a fresh loop started on the new code, the kill logged.
#: The 2026-12-09/10 loop that sat in stale_checkout refusal for fourteen
#: hours, ignored the interrupt, and blocked the restart for two hours until
#: a manual kill is exactly this case.
RESTART_WAIT_BOUND_S="${RESTART_WAIT_BOUND_S:-1200}"    # 20 minutes suggested
LOOP_CODE_STATE="${LOOP_CODE_STATE:-$HOME/.config/dev-org/loop-code-state}"

#: Rewrite the loop-code state file with the given ``key=value`` fields. The
#: earlier ``asked_at`` is carried forward unless a new one is given, so no
#: rewrite forgets the last request and RESTART_MIN_PERIOD always holds: on
#: 18 Dec two rewrites dropped it and the watch asked thrice in 11 minutes
#: (issue #1618).
write_loop_code_state() {
    local field asked_at=""
    case " $* " in
        *" asked_at="*) ;;
        *) [ -f "$LOOP_CODE_STATE" ] && asked_at=$(sed -n 's/^asked_at=//p' "$LOOP_CODE_STATE" | tail -1) ;;
    esac
    {
        for field in "$@"; do printf '%s\n' "$field"; done
        [ -z "$asked_at" ] || printf 'asked_at=%s\n' "$asked_at"
    } >"$LOOP_CODE_STATE"
}
#: The hand-off a restarting loop writes (t-GH-1098): the issues it still
#: finishes, and its process id. While that process lives, a fresh loop on the
#: new code may start beside it and fill the free lanes; it treats the named
#: issues as held, so it never takes one already in flight.
#: The picking lease (t-GH-1200): the one loop allowed to pick new work. A
#: loop asked to stop gives it up at its next cycle boundary and only drains.
LOOP_PICKER="${LOOP_PICKER:-${DEVORG_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/dev-org}/loops/picker.json}"

LOOP_DRAINING="${LOOP_DRAINING:-${DEVORG_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/dev-org}/loop-draining}"

#: Whether the pid file ``$1`` names at least one live process.
names_live_pid() {
    local pid
    [ -f "$1" ] || return 1
    for pid in $(grep -o '"pid": *[0-9]*' "$1" | grep -o '[0-9]*$'); do
        kill -0 "$pid" 2>/dev/null && return 0
    done
    return 1
}

#: Whether the loop asked to stop has handed off, so a fresh loop on the new
#: code starts on the free lanes now: a live loop drains (the hand-off file
#: names it; it may name several, t-GH-1297) and no live loop still holds the
#: picking lease. Asking the lease keeps a second code advance during draining
#: from starting a third loop beside the one still picking, while the older
#: draining loop never holds the hand-off back. Returns 0 = start a fresh loop.
loop_handed_off() {
    names_live_pid "$LOOP_DRAINING" || return 1
    ! names_live_pid "$LOOP_PICKER"
}

#: Whether the merge range ``$1..$2`` changed anything the running loop
#: executes (DEL-R58). Only a path in ``RESTART_PATHS_REGEX`` — the program's
#: source, its dependencies, or the scripts the loop calls — earns a restart;
#: a diff that touches only the specification, documentation, tests or CI
#: returns 1 (no restart). A diff that cannot be read (a stale ``started``
#: SHA) is a miss: the loop keeps running and the caller logs why.
code_change_needs_restart() {
    local base="$1" head="$2" path
    while IFS= read -r path; do
        [ -n "$path" ] || continue
        printf '%s\n' "$path" | grep -Eq "$RESTART_PATHS_REGEX" && return 0
    done < <(git -C "$DEV_ORG_HOME" diff --name-only "$base" "$head" 2>/dev/null)
    return 1
}

#: Whether any merged commit body in the range ``$1`` asks for a restart
#: (DEL-R58). A squash-merged pull request carries its description into the
#: commit, so a body that asks for one is visible here even for a change that
#: touches no executed path (a config semantic, an activation switch). This
#: complements the merged-PR read below: it sees bodies a *merge commit* or a
#: *squash commit* carries, while ``merged_pull_requests_ask_restart`` sees
#: the same bodies when the PR was rebase-merged and the description never
#: lands in a commit. The ``RESTART_ASK_REGEX`` names the explicit
#: ``Restart: yes`` trailer, so a body that only mentions the word "restart"
#: in passing is never a request.
merged_commit_asks_restart() {
    local range="$1"
    git -C "$DEV_ORG_HOME" log --format=%B "$range" 2>/dev/null \
        | grep -Eiq "$RESTART_ASK_REGEX"
}

#: Whether a merged pull request in the window asks for a restart (DEL-R58).
#: dev-org merges its own pull requests with ``gh pr merge --auto --rebase``
#: (src/dev_org/core/merge.py, ADR-DEV-011/012), so the pull request's body
#: never lands in the range's commits — the commit-body read above cannot see
#: a rebase-merged description. The body of a merged pull request lives in
#: GitHub, so this asks GitHub itself: one bounded ``gh pr list`` reads the
#: merged pull requests, only those merged at-or-after the commit the running
#: loop started with count ("merged since it started"), and each body is
#: checked for the ``Restart: yes`` trailer. A read that fails (no gh, a hung
#: gh, an unresolvable anchor time) is a miss: the loop keeps running, never
#: a false restart.
merged_pull_requests_ask_restart() {
    local base="$1" since_epoch since_iso bodies
    since_epoch=$(git -C "$DEV_ORG_HOME" show -s --format=%ct "$base" 2>/dev/null) || return 1
    [ -n "$since_epoch" ] && [ "$since_epoch" -gt 0 ] || return 1
    since_iso=$(date -u -d "@$since_epoch" '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null) || return 1
    bodies=$(timeout "$MERGED_PR_TIMEOUT_S" gh pr list -R "$REPO" --state merged --limit 100 \
        --json number,mergedAt,body \
        --jq ".[] | select(.mergedAt >= \"$since_iso\") | .body" 2>/dev/null) || return 1
    [ -n "$bodies" ] || return 1
    printf '%s\n' "$bodies" | grep -Eiq "$RESTART_ASK_REGEX"
}

#: Whether a code advance needs a loop restart at all (DEL-R58): the merged
#: range changed an executed path (source, dependencies, the scripts the loop
#: calls), a merged commit body asks for one, or a merged pull request asks
#: for one in its body. Returns 0 = restart now, 1 = leave the loop running.
code_advance_restart_needed() {
    local base="$1" head="$2"
    code_change_needs_restart "$base" "$head" && return 0
    merged_commit_asks_restart "$base..$head" && return 0
    merged_pull_requests_ask_restart "$base" && return 0
    return 1
}

loop_code_advanced() {
    # Whether the rig code advanced past the running loop and a graceful
    # restart should happen; 0 = handled now, 1 = nothing to do this round.
    local now_code started requested asked_at now
    now_code=$(git -C "$DEV_ORG_HOME" rev-parse HEAD 2>/dev/null || true)
    [ -n "$now_code" ] || return 1
    if [ ! -f "$LOOP_CODE_STATE" ]; then
        printf 'started=%s\n' "$now_code" >"$LOOP_CODE_STATE"
        return 1
    fi
    started=$(sed -n 's/^started=//p' "$LOOP_CODE_STATE" | tail -1)
    requested=$(sed -n 's/^requested=//p' "$LOOP_CODE_STATE" | tail -1)
    asked_at=$(sed -n 's/^asked_at=//p' "$LOOP_CODE_STATE" | tail -1)
    if [ -n "$requested" ]; then
        # A graceful restart was requested. Give the loop the bound to honour
        # the interrupt at its boundary; a loop that still runs past the bound
        # with no live delivery work does no delivery at all, so the watch
        # kills it and starts a fresh loop on the new code, logging the kill
        # and its reason (issue #597 AC1). A loop that has handed off its
        # in-flight issues finishes them itself, so a fresh loop starts beside
        # it at once and keeps the free lanes working (t-GH-1098). Every code
        # advance takes this path once the old loop stops picking (t-GH-1297).
        if loop_handed_off; then
            log "code advance: old loop finishes its deliveries; fresh loop starts on the free lanes"
            start_loop
            return 0
        fi
        if loop_restart_overdue; then
            log "code advance: loop still running past ${RESTART_WAIT_BOUND_S}s of refused stop ($started -> $now_code); killing and starting fresh"
            kill_loop_processes
            sleep 2
            start_loop_without_stepping_on_live_delivery
            return 0
        fi
        return 1                             # within the bound, or a live session holds the wait
    fi
    [ "$started" != "$now_code" ] || return 1  # no code advance
    # DEL-R58: restart only when the merged change needs it — the commits since
    # the loop started changed the program's source, its dependencies or the
    # scripts the loop calls, or a merged pull request asked for a restart (in
    # a commit body, or in the merged pull request's own body read from
    # GitHub). A change to only the specification, documentation, tests or CI
    # leaves the running loop alone; the reason is logged once per new
    # advance. The judgment runs once per new head (``last_seen`` remembers
    # the judged one): the base and head are the same, so a re-judgment would
    # answer the same, and the bounded merged-PR read is not paid every round.
    last_seen=$(sed -n 's/^last_seen=//p' "$LOOP_CODE_STATE" | tail -1)
    if [ "$last_seen" = "$now_code" ]; then
        return 1                             # this head was already judged: nothing new
    fi
    if ! code_advance_restart_needed "$started" "$now_code"; then
        write_loop_code_state "started=$started" "last_seen=$now_code"
        log "code advanced ($started -> $now_code); loop keeps running: only spec, documentation, tests or CI changed"
        return 1
    fi
    [ -f "$BLOCKED_FILE" ] && { log "code advance: holding off while BLOCKED"; return 1; }
    now=$(now_s)
    [ $((now - ${asked_at:-0})) -ge "$RESTART_MIN_PERIOD" ] || return 1
    write_loop_code_state "started=$started" "asked_at=$now" "requested=$now_code"
    log "code advanced ($started -> $now_code); graceful restart at the next cycle boundary"
    (cd "$DEV_ORG_HOME" && timeout 60 env -u OPENAI_API_KEY uv run dev-org interrupt >>"$LOG" 2>&1)
    return 0
}

#: Whether a pending code-advance restart has waited past the bound with no
#: live delivery work, so the refusing loop must be killed and replaced.
#: Returns 0 = force the restart now, 1 = keep waiting. The bound is measured
#: from when the interrupt was requested (``asked_at``), so a request always
#: expires; a loop that is mid-delivery never reaches this — a live engine
#: session (the trace's authoritative signal, issue #529) or a live delivery
#: process always extends the wait, so the bound is never counted against a
#: session's stale predecessor (the "requested" marker that outlived the work
#: it interrupted). A refusing loop journals no live session, so its window
#: runs out and it is taken down (issue #597 AC1/AC2).
loop_restart_overdue() {
    local requested asked_at now session
    requested=$(sed -n 's/^requested=//p' "$LOOP_CODE_STATE" | tail -1)
    [ -n "$requested" ] || return 1        # no pending restart
    asked_at=$(sed -n 's/^asked_at=//p' "$LOOP_CODE_STATE" | tail -1)
    # A live engine session always extends the wait: the kill never touches
    # a delivery that is mid-work. The trace is the authoritative liveness
    # signal (issue #529), with the process guard as a second net.
    session=$(live_trace_session)
    if [ -n "$session" ]; then
        log "code-advance restart still waiting (live session $session; trace activity renews the ${RESTART_WAIT_BOUND_S}s bound)"
        return 1
    fi
    if live_delivery_running; then
        log "code-advance restart still waiting (live delivery process)"
        return 1
    fi
    [ "${asked_at:-0}" -gt 0 ] || return 1  # no request time to measure: keep waiting
    now=$(now_s)
    [ $((now - asked_at)) -ge "$RESTART_WAIT_BOUND_S" ] || return 1  # well within the bound
    return 0
}

loop_running() {
    pgrep -f "$LOOP_PATTERN" >/dev/null 2>&1
}

#: How long the loop may go without journaling any event before it is treated
#: as stuck. A live engine session journals a session.started / task.progress
#: at least every poll (5 s); a loop whose session hangs (a cold engine that
#: never answers) would sit alive and silent for the whole night. The lease
#: TTL (issue #253) makes the restart safe: the stuck run's claim expires and
#: a fresh loop takes the issue over.
STUCK_AFTER_S=1200   # 20 minutes: an in-flight attempt gets its full 30-min window, a real hang still dies
LOOP_EVENTS="${LOOP_EVENTS:-$HOME/.config/dev-org/follow.jsonl}"
#: Where scripts/night-blockage.sh writes its operator notice; the health
#: call names it when a blockage is active.
BLOCKED_FILE="${BLOCKED_FILE:-$HOME/.config/dev-org/BLOCKED.md}"

loop_stuck() {
    # A loop is stuck only when it has been alive long enough to have
    # journaled something and then gone silent. The loop's own start time is
    # the baseline: a freshly started loop (or one whose trace was cleared)
    # must not be killed before it has had a chance to write. Once the loop
    # has been running for more than STUCK_AFTER_S, the trace's newest event
    # must be recent; an old one means the engine session is hanging.
    #
    # A live delivery session is not a hang, even when the trace is silent:
    # the engine can sit in one long model request without writing progress
    # for longer than the stuck window (observed Dec 2026: the 1200s kill took
    # a live delivery — mid-edit, no commit, no PR — leaving an aborted
    # worktree behind, five BLOCKED episodes in twelve hours, issue #529). The
    # engine's own trace is the authoritative signal for a live session
    # (issue #529): the app's core decides it from the recorded session, so a
    # session that runs as a separate process the pgrep pattern below would
    # miss is still recognised. A live delivery process carries the same
    # meaning. Either way the loop is busy: wait, never kill, and log why so a
    # night that sits silent for 20+ minutes stays explainable.
    local loop_pid last last_epoch started_epoch now live
    loop_pid=$(pgrep -f "$LOOP_PATTERN" | head -1)
    [ -n "$loop_pid" ] || return 1
    # lstart is locale-dependent (e.g. "to. des." in Norwegian); parse in C.
    started_epoch=$(LC_ALL=C ps -o lstart= -p "$loop_pid" 2>/dev/null | LC_ALL=C xargs -I{} date -d "{}" +%s 2>/dev/null || echo 0)
    now=$(date +%s)
    # Not stuck before the loop has had its full window to journal.
    [ "$started_epoch" -gt 0 ] && [ $((now - started_epoch)) -lt "$STUCK_AFTER_S" ] && return 1
    last_epoch=$(last_event_epoch)
    [ "$last_epoch" -gt 0 ] && [ $((now - last_epoch)) -gt "$STUCK_AFTER_S" ] || return 1
    # The trace went silent for the whole stuck window. A live engine session
    # is not a hang, however it runs; the process guard adds a second net.
    live=$(live_trace_session)
    if [ -n "$live" ]; then
        log "wait (live session $live); trace silent >${STUCK_AFTER_S}s"
        return 1
    fi
    if live_delivery_running; then
        log "wait (live delivery process); trace silent >${STUCK_AFTER_S}s"
        return 1
    fi
    # Genuinely hung: silent for the window and no live session at all.
    return 0
}

#: The live delivery engine session the trace records, or empty when none is
#: open (issue #529). The liveness decision lives in the app's core
#: (dev_org.core.delivery.live_engine_session_from_trace), so the watch and its
#: regression tests share the exact same logic and cannot drift: the trace — the
#: engine's own recorded work — is the authoritative signal, not a process
#: pattern that misses a separate engine/ACP process. Best-effort: a trace that
#: cannot be read, or an environment that cannot run the decision, yields empty
#: and the caller falls back to its process guard (never a false kill).
live_trace_session() {
    (cd "$DEV_ORG_HOME" && timeout 5 uv run python - "$LOOP_EVENTS" <<'PY' ) 2>/dev/null
import sys
from dev_org.core.delivery import live_engine_session_from_trace


def main() -> None:
    try:
        session = live_engine_session_from_trace(sys.argv[1])
    except Exception:  # noqa: BLE001 - a failed decision never kills the loop
        return
    if session:
        print(session.get("task_id") or "")


if __name__ == "__main__":
    main()
PY
}

#: The issues a live delivery session is working on, one ``GH-<number>`` per
#: line, or nothing when no session is live. dev-org shows a running delivery
#: through its tmux view and follow process, both of which carry the
#: ``t-GH-<number>`` / ``devorg-t-GH-<number>`` tag in their command line. The
#: issues are reported (not just a yes/no) so a wait can name exactly which
#: delivery the watch is holding a restart for. The blocked-branch cleanup
#: (night-blockage.sh) distinguishes live sessions from aborted ones with the
#: same process tag, so the two scripts agree on what "live" means.
live_delivery_issue() {
    # A t-GH tag names a *live* delivery only while the delivery loop runs:
    # the tmux view and follow processes carry the tag, but when the loop is
    # down (crashed, or between graceful restarts) they are dead echoes — a
    # hung ``tmux new-session`` client or a leftover view whose command line
    # embeds the tag (2026-12-11 and 2026-12-12: both nights such a leftover
    # blocked the code-advance restart and no fresh loop was started until it
    # was killed by hand). The scan runs only while a loop runs, and a tag
    # process older than that loop is a leftover it ignores but never kills
    # (issue #1220, scripts/night-watch-leftover.sh).
    loop_running || return 0
    . "$SCRIPT_DIR/night-watch-leftover.sh" && live_tag_issues
}

#: Whether any delivery session is live right now. dev-org shows a running
#: delivery through its tmux view and follow process, both of which carry the
#: ``t-GH-<number>`` tag in their command line. A hit means the loop is
#: waiting on an engine, so it must not be killed as stuck; the blocked-
#: branch cleanup (night-blockage.sh) already distinguishes live sessions
#: from aborted ones the same way.
live_delivery_running() {
    [ -n "$(live_delivery_issue)" ]
}

#: The newest event's occurred_at as a Unix epoch, or 0 when none is readable.
#: The timestamp carries a UTC offset (``+00:00``), so the character class
#: must include ``+`` (and ``:``/``.``); without it the parse yields nothing
#: and the health report would always claim an empty last event — making the
#: stuck check blind to a loop that has actually gone silent.
last_event_epoch() {
    local last
    last=$(tail -c 4000 "$LOOP_EVENTS" 2>/dev/null \
        | grep -o '"occurred_at": *"[^"]*"' \
        | tail -1 \
        | sed -n 's/.*"\([0-9T:.+-]*\)".*/\1/p')
    [ -n "$last" ] || { echo 0; return; }
    date -d "$last" +%s 2>/dev/null || echo 0
}

#: Whether ``gh`` answers within the bound (``GH_PROBE_TIMEOUT_S``). The probe is
#: one bounded call (``gh auth status``) — cheap, no per-issue calls (BC2). A
#: clean answer exits 0; an error (auth missing, network) exits 1 but is *not* a
#: hang; only a timeout — measured, never a kill-of-gh — is a hang. The separate
#: exit codes let the self-heal tell "hung" from "just not authed".
gh_hung() {
    local rc
    timeout "$GH_PROBE_TIMEOUT_S" gh auth status >/dev/null 2>&1
    rc=$?
    # timeout(1) exits 124 when the command was killed by the bound: a hang.
    [ "$rc" -eq 124 ]
}

#: The oauth token named in ~/.git-credentials, or empty. Accepts the modern
#: ``https://oauth2:TOKEN@github.com`` and the ssh-style ``oauth:<TOKEN>``; a
#: credential line that names no token (a plain username) yields empty so the
#: self-heal never writes a placeholder. Read-only: the credentials are never
#: printed and never changed.
git_credentials_token() {
    [ -r "$GIT_CREDENTIALS" ] || return 1
    # Accept the modern ``https://oauth2:TOKEN@github.com`` and the ssh-style
    # ``oauth:<TOKEN>``; a credential that names no token yields empty so the
    # self-heal never writes a placeholder. Read-only: never printed, never
    # changed.
    local token
    token=$(sed -n \
        -e 's#https://oauth2:\([^@]*\)@github\.com.*#\1#p' \
        -e 's#https://\([^:]*\):x-oauth-basic@github\.com.*#\1#p' \
        -e 's#https://oauth:\([^@]*\)@github\.com.*#\1#p' \
        "$GIT_CREDENTIALS" | head -1)
    [ -n "$token" ] || return 1
    printf '%s' "$token"
}

#: Record one self-heal action on the structured report the morning scan and the
#: health screen read (BL5). One JSON line per event, written atomically (append
#: to a temp, rename) so a crash mid-write never leaves a torn line the scan
#: cannot parse.
record_self_heal() {
    local class="$1" action="$2" detail="${3:-}" entry
    entry=$(printf '{"ts":%s,"class":"%s","action":"%s","detail":"%s"}' \
        "$(date +%s)" "$class" "$action" "$detail")
    # Append atomically: carry the current report into a temp, append the new
    # line, then rename — a crash mid-write never leaves a torn line the scan
    # cannot parse, and two events never clobber each other (the temp is the
    # accumulate buffer, the rename publishes it whole).
    cp "$SELF_HEAL_REPORT" "$SELF_HEAL_REPORT.tmp" 2>/dev/null || : >"$SELF_HEAL_REPORT.tmp"
    printf '%s\n' "$entry" >>"$SELF_HEAL_REPORT.tmp"
    mv "$SELF_HEAL_REPORT.tmp" "$SELF_HEAL_REPORT"
    log "self-heal [$class] $action${detail:+: $detail}"
}

#: The moment now as a Unix epoch. Routed through a function so a regression
#: test can pin the clock (a fake ``now_s``) and prove the silence bound
#: without waiting the bound out in real time.
now_s() {
    date +%s
}

#: The longest bounded child call of the current round, as a shell value the
#: heartbeat writes. Records how long a call actually ran even when it stayed
#: under the bound, so a chronically slow call is visible in the health screen
#: even if it never tripped.
LONGEST_CALL_S=0
LONGEST_CALL_NAME=""

#: Run one per-cycle child call under the bound (``MERGE_CALL_TIMEOUT_S``),
#: timed, and record the round's longest call. A hung child (the 2026-12-10
#: night-blockage.sh) returns non-zero at the bound instead of stalling the
#: cycle silently; the duration lands in the heartbeat so the health view can
#: name the longest-running call (issue #580 AC4).
bounded_child() {
    local label="$1" start rc duration
    shift
    start=$(now_s)
    timeout "$MERGE_CALL_TIMEOUT_S" "$@" 2>/dev/null
    rc=$?
    duration=$(( $(now_s) - start ))
    if [ "$duration" -gt "$LONGEST_CALL_S" ]; then
        LONGEST_CALL_S=$duration
        LONGEST_CALL_NAME=$label
    fi
    return $rc
}

#: Write the merge-pass heartbeat: when the pass last completed, and the
#: longest bounded child call it took. One field per line, like
#: ``loop-code-state``, written atomically (temp + rename) so a crash never
#: leaves a torn field the health view cannot parse. Called after every merge
#: pass in the round loop and after the health call's own pass.
merge_heartbeat() {
    local tmp
    tmp="$MERGE_PASS_HEARTBEAT.tmp"
    {
        printf 'last_pass_ts=%s\n' "$(now_s)"
        printf 'silent_bound_s=%s\n' "$MERGE_SILENT_AFTER_S"
        printf 'longest_call_s=%s\n' "$LONGEST_CALL_S"
        printf 'longest_call=%s\n' "$LONGEST_CALL_NAME"
    } >"$tmp"
    mv "$tmp" "$MERGE_PASS_HEARTBEAT"
}

#: The heartbeat's ``last_pass_ts`` epoch, or 0 when none is readable. A
#: freshly started watch has not written one yet; its first pass does.
merge_last_pass_epoch() {
    local last
    last=$(sed -n 's/^last_pass_ts=//p' "$MERGE_PASS_HEARTBEAT" 2>/dev/null | tail -1)
    [ -n "$last" ] && echo "$last" || echo 0
}

#: Whether there is merge work for the pass right now: at least one open,
#: non-draft PR that is not partial. Bounded like every child call, so the
#: silence check itself cannot hang the round; a gh that will not answer
#: inside the bound reports no work (the gh-hang probe/block already reports
#: a hung gh loudly).
open_non_draft_prs_exist() {
    local result
    result=$(timeout "$MERGE_CALL_TIMEOUT_S" gh pr list -R "$REPO" --state open \
        --json number,isDraft,labels \
        --jq '[.[] | select(.isDraft|not) | select([.labels[].name] | index("partial") | not)] | length' 2>/dev/null)
    [ "$result" -ge 1 ] 2>/dev/null
}

#: Whether the merge pass is fault-silent: it has not run for longer than the
#: bound, the org is not BLOCKED (a blocked night is expected silence), and
#: there are open non-draft PRs the pass should be merging. Only then is a
#: silence a fault the watch must restart and surface loudly. Returns 0
#: (fault) or 1 (not silent).
merge_pass_silent() {
    local last now
    last=$(merge_last_pass_epoch)
    [ "$last" -gt 0 ] || return 1         # a fresh start: not yet a fault
    now=$(now_s)
    [ $((now - last)) -gt "$MERGE_SILENT_AFTER_S" ] || return 1  # recent: fine
    [ -f "$BLOCKED_FILE" ] && return 1    # blocked: silence is expected
    open_non_draft_prs_exist || return 1  # nothing to merge: not a fault
    return 0
}

#: Write a fresh merge heartbeat (no longest call yet), the "reconciled" state
#: a fresh watch restarts from so a self-restart is not instantly re-judged
#: silent. Written atomically like every state file it mirrors.
heartbeat_reset() {
    local tmp
    tmp="$MERGE_PASS_HEARTBEAT.tmp"
    {
        printf 'last_pass_ts=%s\n' "$(now_s)"
        printf 'silent_bound_s=%s\n' "$MERGE_SILENT_AFTER_S"
        printf 'longest_call_s=0\n'
        printf 'longest_call=\n'
    } >"$tmp"
    mv "$tmp" "$MERGE_PASS_HEARTBEAT"
}

#: Restart the watch itself on a fault-silent merge pass (issue #580 AC1/AC2),
#: for the main-loop context: this process IS the bare watch it is replacing.
#: The silence is logged loudly to night-watch.log and recorded on the
#: self-heal report the morning scan reads, then a *fresh* watch reconciles the
#: same state as today's start: its own heartbeat starts fresh and its first
#: pass re-runs ``merge_green_prs`` one PR at a time, never over a draft or a
#: protected PR (both gates live in the pass itself). ``exec`` replaces only
#: this watch's process, so a live delivery loop is never touched (AC2).
watch_restart_self() {
    local why="$1"
    log "!!! merge pass silent ($why); restarting the watch"
    record_self_heal "merge-pass" "restarted the watch on a silent merge pass" "$why"
    heartbeat_reset  # reconcile as today's start, so the fresh pass is not instantly re-judged
    exec env -u OPENAI_API_KEY bash "$0" >>"$LOG" 2>&1
}

#: The health path's self-restart, which cannot re-exec its own one-shot cargo:
#: it replaces the *running* bare watch (never the delivery loop), records the
#: silence loudly, and reconciles a fresh heartbeat so a fresh instance resumes.
restart_running_watch() {
    local why="$1" pid
    log "!!! merge pass silent ($why); restarting the running watch"
    record_self_heal "merge-pass" "restarted the watch on a silent merge pass" "$why"
    for pid in $(pgrep -f "$NIGHT_WATCH_PATTERN"); do
        kill "$pid" 2>/dev/null
    done
    heartbeat_reset
    (cd "$DEV_ORG_HOME" && exec env -u OPENAI_API_KEY nohup bash scripts/night-watch.sh >>"$LOG" 2>&1 </dev/null &)
    log "watch restarted on a silent merge pass"
}

#: Self-heal a hung ``gh`` by writing ``oauth_token`` into the gh hosts config
#: from ``~/.git-credentials`` (mode 600), then retry once (BH2). A hang whose
#: cause the configuration can fix — the token lives in a dead keyring while the
#: plain ``~/.git-credentials`` still holds it — is repaired here, never reported
#: as a silent stop. On success the retry answers and the night continues; if the
#: token source yields nothing or the retry still hangs, BLOCKED is written with
#: the exact manual fix (the operator's morning screen names it), which is the
#: correct outcome for a cause the rig cannot fix by itself.
gh_self_heal() {
    local hosts_dir token
    hosts_dir=$(dirname "$GH_HOSTS_YML")
    token=$(git_credentials_token)
    if [ -n "$token" ]; then
        mkdir -p "$hosts_dir"
        # Never overwrite an existing non-empty hosts.yml wholesale: merge the
        # oauth_token for github.com into it. A minimal write is enough for the
        # common case (the file does not yet exist, or holds only this host).
        if [ ! -f "$GH_HOSTS_YML" ]; then
            printf 'github.com:\n    oauth_token: %s\n    git_protocol: ssh\n' "$token" >"$GH_HOSTS_YML"
        else
            # Rewrite in place: drop the old oauth_token line for github.com and
            # append ours, so the file is not merged twice onto the same line.
            grep -v '^    oauth_token: ' "$GH_HOSTS_YML" >"$GH_HOSTS_YML.tmp" \
                && printf '    oauth_token: %s\n' "$token" >>"$GH_HOSTS_YML.tmp" \
                && mv "$GH_HOSTS_YML.tmp" "$GH_HOSTS_YML"
        fi
        chmod 600 "$GH_HOSTS_YML" 2>/dev/null || true
        record_self_heal "gh-hang" "wrote oauth_token from git-credentials"
        if gh_hung; then
            record_self_heal "gh-hang" "self-heal did not answer; blocked"
            {
                echo "DEV-ORG BLOCKED"
                echo ""
                echo "gh still does not answer after a self-heal re-wrote oauth_token into $GH_HOSTS_YML."
                echo ""
                echo "Resume: check the token is current, run gh auth login and gh auth status."
            } >"$BLOCKED_FILE"
            return 1
        fi
        return 0
    fi
    # No token to recover from: this is an operator fix, written loudly (BH2).
    record_self_heal "gh-hang" "no git-credentials token; blocked"
    {
        echo "DEV-ORG BLOCKED"
        echo ""
        echo "github (gh) does not answer and $GIT_CREDENTIALS holds no token to self-heal from."
        echo ""
        echo "Resume: run gh auth login (browser or token paste), then verify with gh auth status."
    } >"$BLOCKED_FILE"
    return 1
}

#: Where the watch records the last day it backed the store up, so the daily
#: backup runs once a day and not on every round (t-GH-276).
BACKUP_LAST_RUN="${BACKUP_LAST_RUN:-$HOME/.config/dev-org/backup-last-run}"
#: The command that takes a day's backup, run from ``$DEV_ORG_HOME``; a
#: regression test can repoint it at a fake so the watch never touches a real
#: store under test. The date is a seam the same way, so a test can pin the
#: clock instead of waiting a day.
BACKUP_CMD="${BACKUP_CMD:-env -u OPENAI_API_KEY uv run dev-org backup}"
BACKUP_DATE_CMD="${BACKUP_DATE_CMD:-date -u '+%Y-%m-%d'}"

#: Run the store's daily backup, at most once per calendar day (t-GH-276).
#: ``dev-org backup`` writes a dated dump under the state folder, keeps the
#: newest seven, and journals a store.backed_up event; a failure writes its
#: reason to the event trace and to this same night-watch log before the
#: command returns non-zero. The date marker makes the once-a-day cadence
#: explicit and idempotent: a watch restarted later the same day does not run
#: it again. Return 0.
run_daily_backup() {
    local today last
    today=$($BACKUP_DATE_CMD 2>/dev/null || true)
    [ -n "$today" ] || return 0
    last=$(cat "$BACKUP_LAST_RUN" 2>/dev/null || true)
    [ "$today" = "$last" ] && return 0   # this day's backup is already done
    if (cd "$DEV_ORG_HOME" && timeout 300 bash -c "$BACKUP_CMD" >>"$LOG" 2>&1); then
        log "store backup stored"
    else
        log "store backup failed (reason on the trace and this log)"
    fi
    # Mark the date whether it succeeded or not, so a dead store does not
    # hammer the command every round; the failure is already logged loudly.
    printf '%s\n' "$today" >"$BACKUP_LAST_RUN"
}

#: Where the watch records the last time it proved the backup restores, so the
#: check runs once a week and not on every round (ADR-DEV-046).
BACKUP_CHECK_LAST_RUN="${BACKUP_CHECK_LAST_RUN:-$HOME/.config/dev-org/backup-check-last-run}"
#: The command that proves the newest dump restores, run from ``$DEV_ORG_HOME``;
#: a regression test can repoint it at a fake so the watch never touches a real
#: store under test. ``--check`` exits non-zero when the dump fails to restore or
#: the newest dump is stale, and journals the ``store.backup_checked`` event.
BACKUP_CHECK_CMD="${BACKUP_CHECK_CMD:-env -u OPENAI_API_KEY uv run dev-org backup --check}"
#: How often the backup check runs: once a week (604800 seconds). A test can
#: shrink it so a weekly cadence is proven in one call.
BACKUP_CHECK_INTERVAL_S="${BACKUP_CHECK_INTERVAL_S:-604800}"

#: Prove the newest backup restores, at most once a week (ADR-DEV-046).
#: ``dev-org backup --check`` restores the newest dump into a database of its
#: own, reads back each table's row count, removes that database, and journals a
#: store.backup_checked event naming the dump, the restore time and the result;
#: a failure (or a stale dump) exits non-zero and is journaled loudly. The epoch
#: marker makes the weekly cadence explicit and idempotent: a watch restarted
#: within the interval does not run it again. Return 0.
run_weekly_backup_check() {
    local now last
    now=$(now_s)
    last=$(cat "$BACKUP_CHECK_LAST_RUN" 2>/dev/null || echo 0)
    [ "$last" -gt 0 ] && [ $(( now - last )) -lt "$BACKUP_CHECK_INTERVAL_S" ] && return 0
    if (cd "$DEV_ORG_HOME" && timeout 900 bash -c "$BACKUP_CHECK_CMD" >>"$LOG" 2>&1); then
        log "store backup checked"
    else
        log "store backup check failed (reason on the trace and this log)"
    fi
    # Mark the run whether it succeeded or not, so a failing check is retried
    # next week, not every round; the failure is already logged loudly.
    printf '%s\n' "$now" >"$BACKUP_CHECK_LAST_RUN"
}

#: Keep ``gh`` reachable before any board read or merge: probe within a bound, and
#: on a hang self-heal once (write oauth_token from git-credentials), then retry.
#: Only an answered ``gh`` lets the loop's board fetch and the watch's merge loop
#: proceed (BC2); a hang is reported, never a silent night stop. A test hooks
#: ``gh_hung``/``gh_self_heal`` so no real call ever happens under test.
ensure_gh_healthy() {
    if gh_hung; then
        record_self_heal "gh-hang" "probe timed out after ${GH_PROBE_TIMEOUT_S}s"
        gh_self_heal
    fi
}

#: Where the watch records that the rig diverged from main and was left alone,
#: so the "rig diverged from main: operator decides" line is logged once per
#: episode, not every round (the log caps at LOG_CAP_LINES). The marker is
#: removed when the rig next advances cleanly.
RIG_DIVERGED_MARKER="${RIG_DIVERGED_MARKER:-$HOME/.config/dev-org/rig-diverged}"

#: Advance the rig's checkout to the delivery pin (t-GH-852), or to origin/main
#: when unpinned (t-GH-657): each pass fetches origin main in the rig, and when
#: the rig's current branch is an ancestor of the *target* it is advanced with
#: ``git merge --ff-only``, so a merged fix reaches the running loop the same
#: round. The target is the pinned known-good dev-org commit when a pin is set,
#: else ``origin/main`` (the old behaviour, kept for unpinned rigs). When a pin
#: is set the rig is never advanced past it on its own: adopting a newer main is
#: ``delivery_pin_step``'s trial, never a plain fast-forward. Never resets,
#: rebases or merges anything that is not a fast-forward: a rig whose HEAD is
#: not an ancestor of the target (it has commits of its own) or whose tree is
#: dirty is left alone and logged once as "rig diverged from main: operator
#: decides". The rig is never advanced while BLOCKED.md exists, and the advance
#: is a separate step from the loop restart (issue #589/loop_code_advanced): a
#: rig advanced during a live delivery still waits for the cycle boundary.
#: Returns 0.
pin_target() {
    # The pinned commit when the operator has chosen one and it exists on main;
    # else origin/main (the unpinned fall-back).
    local pin
    pin=$(cat "$PIN_FILE" 2>/dev/null | tr -d '[:space:]')
    if [ -n "$pin" ] && git -C "$DEV_ORG_HOME" cat-file -e "$pin" 2>/dev/null; then
        printf '%s' "$pin"
        return 0
    fi
    printf '%s' "refs/remotes/origin/main"
    return 0
}

advance_rig() {
    [ -f "$BLOCKED_FILE" ] && return 0   # never advance while blocked
    local old new target
    (cd "$DEV_ORG_HOME" && git fetch -q origin main 2>>"$LOG") || return 0
    old=$(git -C "$DEV_ORG_HOME" rev-parse HEAD 2>/dev/null || true)
    target=$(pin_target)
    new=$(git -C "$DEV_ORG_HOME" rev-parse "$target" 2>/dev/null || true)
    [ -n "$old" ] && [ -n "$new" ] || return 0   # no resolvable HEAD/target
    [ "$old" != "$new" ] || return 0             # already current
    # A dirty tree is not fast-forwardable: leave it alone, and report the
    # divergence once (a marker keeps it off the rotating log).
    # Untracked files never block a fast-forward that does not touch them (git
    # itself refuses when one would be overwritten), so only tracked changes count:
    # on 14.12 a stray settings backup held the rig back for half an hour.
    local dirty
    dirty=$(git -C "$DEV_ORG_HOME" status --porcelain --untracked-files=no 2>/dev/null || printf '')
    if [ -n "$dirty" ]; then
        if [ ! -f "$RIG_DIVERGED_MARKER" ]; then
            log "rig diverged from main: operator decides (uncommitted: $(printf '%s' "$dirty" | head -3 | tr '\n' ' '))"
            printf 'dirty\n' >"$RIG_DIVERGED_MARKER"
        fi
        return 0
    fi
    # A rig branch that is not an ancestor of the target has commits of its
    # own and cannot be fast-forwarded: leave it, and report once.
    if ! git -C "$DEV_ORG_HOME" merge-base --is-ancestor HEAD "$target" 2>/dev/null; then
        if [ ! -f "$RIG_DIVERGED_MARKER" ]; then
            log "rig diverged from main: operator decides"
            printf 'diverged\n' >"$RIG_DIVERGED_MARKER"
        fi
        return 0
    fi
    if (cd "$DEV_ORG_HOME" && git merge --ff-only "$target" 2>>"$LOG"); then
        log "rig advanced $old -> $new"
        rm -f "$RIG_DIVERGED_MARKER"
    fi
    return 0
}

#: Whether a pull request on the new dev-org main, opened by the trial delivery,
#: has every required check green and a CLEAN merge state (t-GH-852, AC2). The
#: trial may only move the pin when its delivery actually opened a pull request
#: whose checks pass; anything else — no PR, a still-pending or failing check, a
#: dirty merge state — is a failed trial. Best-effort: an unanswerable gh is a
#: failed trial, never a false adoption. ``$pr`` is the pull request number.
trial_pr_is_green() {
    local pr="$1"
    [ -n "$pr" ] || return 1
    local state checks
    state=$(timeout "$GH_PROBE_TIMEOUT_S" gh pr view "$pr" -R "$REPO" --json mergeStateStatus \
        --jq '.mergeStateStatus' 2>/dev/null)
    [ "$state" = "CLEAN" ] || return 1
    # All checks green is the whole-suite gate of ADR-DEV-033: a green PR is a
    # green suite, so a passing trial is a spread over the whole codebase.
    if timeout "$GH_PROBE_TIMEOUT_S" gh pr checks "$pr" -R "$REPO" >/dev/null 2>&1; then
        return 0
    fi
    return 1
}

#: The newest dev-org main commit, fetched already, short form (t-GH-852).
pin_main_short() {
    git -C "$DEV_ORG_HOME" rev-parse --short refs/remotes/origin/main 2>/dev/null || printf 'unknown'
}

#: The one known-good trial step (t-GH-852, ADR-DEV-034): when `main` has moved
#: past the pin and this exact main was not already tried, run one trial
#: delivery on it. Only a trial whose pull request checks pass writes the new pin
#: and so lets a later ``advance_rig`` bring the rig onto it. A failed trial
#: keeps the old pin, records the main it failed on (so it is not burnt through
#: again on the *same* main) and journals why to the trace; the next change to
#: main is the next chance to prove. Returns 0.
pin_decision() {
    local pin tried main short
    pin=$(cat "$PIN_FILE" 2>/dev/null | tr -d '[:space:]')
    tried=$(cat "$PIN_TRIED_FILE" 2>/dev/null | tr -d '[:space:]')
    [ -n "$pin" ] || return 0   # unpinned rigs keep their old behaviour
    # Never run a trial over a live delivery: the trial moves the rig checkout,
    # and two deliveries in flight on it risk corrupting each other's work. The
    # next round retries once the live session has gone (the same guard the
    # loop restart uses).
    if live_delivery_running; then
        log "pin: trial waits for a live delivery session"
        return 0
    fi
    main=$(git -C "$DEV_ORG_HOME" rev-parse refs/remotes/origin/main 2>/dev/null || true)
    [ -n "$main" ] || return 0
    [ "$main" != "$pin" ] || return 0        # on the pin: nothing to adopt
    [ "$main" != "$tried" ] || return 0      # this main already failed: wait for the next change
    short=$(pin_main_short)
    # One trial delivery on the new main. It must run against the *new* code,
    # so the rig is pointed at it for a single delivery under a fresh loop, and
    # the resulting pull request's checks decide adoption.
    log "pin: main moved past the pin ($(printf '%s' "$pin" | cut -c1-12) -> $short); running one trial delivery"
    if run_pin_trial "$main" "$short"; then
        _write_pin "$main"
        _journal_pin "pin.moved" "the trial delivery's pull request passed; the pin moves to $short"
        log "pin: trial delivery passed; delivery pin moved to $short"
    else
        printf '%s\n' "$main" >"$PIN_TRIED_FILE"
        _journal_pin "pin.trial_failed" "keeping the delivery pin; a trial on $short failed"
        log "pin: trial delivery failed on $short; keeping the pin"
    fi
    return 0
}

#: Write the pin file atomically (t-GH-852), the bash mirror of service._write_pinned_code.
_write_pin() {
    local sha="$1"
    mkdir -p "$(dirname "$PIN_FILE")"
    printf '%s\n' "$sha" >"$PIN_FILE.tmp" && mv "$PIN_FILE.tmp" "$PIN_FILE"
}

#: Journal one pin event to the follow trace via the loop's own service function,
#: best-effort (t-GH-852, AC3: a failed trial writes why to the trace).
_journal_pin() {
    local event_type="$1" payload="$2"
    (cd "$DEV_ORG_HOME" && timeout 30 env -u OPENAI_API_KEY uv run python - "$event_type" "$payload" <<'PY') 2>/dev/null
import sys
from dev_org import service
service._journal_pin_event(sys.argv[1], {"trace": sys.argv[2]})
PY
}

#: Run one trial delivery on the new main and return only when its pull request
#: is green. The rig is checked out at the new main for the delivery (the trial
#: must prove the *new* code delivers), then restored to the pinned commit. A
#: green pull request (trial_pr_is_green) means the new version is proven.
run_pin_trial() {
    # A trial is a real delivery: it needs the loop's selection and delivery
    # machinery, so dev-org runs a single `--loop --max-cycles 1` pass against a
    # checkout on the candidate main. The checkout is moved here and restored
    # after, so no live delivery is ever run on unproven code for more than the
    # one trial delivery. The opened pull request is read off the follow trace
    # (the delivery's own ``pr.opened`` event), not stdout.
    local main="$1" short="$2" pr
    (cd "$DEV_ORG_HOME" \
        && git fetch -q origin main 2>>"$LOG" \
        && git reset -q --hard "$main") || return 1
    (cd "$DEV_ORG_HOME" || exit; read_loop_env; timeout 900 env -u OPENAI_API_KEY uv run dev-org work --loop --max-cycles 1 --interval 0 >>"$LOG" 2>&1)
    # Restore the rig to the pin regardless of the trial's outcome.
    (cd "$DEV_ORG_HOME" && git reset -q --hard "$(cat "$PIN_FILE" 2>/dev/null | tr -d '[:space:]')" 2>>"$LOG" || true)
    # The newest pr.opened the trial's delivery journaled, a bare number.
    pr=$(tail -c 400000 "$LOOP_EVENTS" 2>/dev/null \
        | grep '"event_type": *"pr.opened"' \
        | tail -1 \
        | sed -n 's/.*"pr": *\([0-9]*\).*/\1/p' || true)
    [ -n "$pr" ] || return 1
    if trial_pr_is_green "$pr"; then
        _journal_pin "pin.trial" "trial delivery on $short opened PR #$pr with green checks"
        return 0
    fi
    _journal_pin "pin.trial" "trial delivery on $short opened PR #$pr whose checks are not green"
    return 1
}

#: Grow and restart the delivery loop: if it is not running, start it (never
#: over a live delivery); otherwise restart it on a code advance, and kill and
#: restart a genuinely stuck one (silent-past-the-bound with no live session).
#: A loop that refused a stale checkout gets the rig synced first (t-GH-1404).
. "$SCRIPT_DIR/night-watch-stale-sync.sh" 2>/dev/null || stale_sync_before_start() { return 0; }
. "$SCRIPT_DIR/night-watch-block-lift.sh" 2>/dev/null || lift_measured_block() { return 0; }
ensure_loop_healthy() {
    if ! loop_running; then
        # Test hook: a --health test never starts the real loop.
        [ "${NIGHT_WATCH_NO_START:-0}" = "1" ] && return 0
        stale_sync_before_start && start_loop_without_stepping_on_live_delivery; return 0
    fi
    # Graceful restart when the rig code advanced past the running loop
    # (operator decision 2026-12-09): the request is boundary-graceful, so a
    # mid-flight delivery finishes; the fresh loop then runs the merged code.
    loop_code_advanced && return
    if loop_stuck; then
        log "loop stuck: no event for >${STUCK_AFTER_S}s; restarting"
        kill_loop_processes
        sleep 2
        start_loop_without_stepping_on_live_delivery
    fi
}

#: The loop's pid record, its kill and its end report (issue #2256).
. "$SCRIPT_DIR/night-watch-loop-pid.sh" 2>/dev/null || true
. "$SCRIPT_DIR/night-watch-loop-env.sh" 2>/dev/null || read_loop_env() { log "loop settings not read again: night-watch-loop-env.sh is missing"; }

start_loop() {
    log_old_loop_end
    # A fresh loop, once per round; nohup keeps it alive after the watch dies.
    # OPENAI_API_KEY is unset so the engine's own key (the configured
    # provider) is used, never a stray environment key. The code the loop is
    # started with is recorded, so a later code advance is measured against it.
    # `exec` replaces the background subshell with the loop itself. Without
    # it a bash copy of this script stayed behind as the loop's waiting
    # parent, and dedupe_watch elected that copy cycler, so the real watch
    # retired itself and no round ran again (#792).
    # DEVORG_RESTART_OWNER tells the loop this watch alone restarts it on new
    # code, once per RESTART_MIN_PERIOD, so the loop's own code watch stays off
    # (issue #1662: two restarters restarted it three times in 30 minutes).
    # The pid is recorded so a kill takes only this loop (issue #2256).
    (cd "$DEV_ORG_HOME" || exit; read_loop_env; exec env -u OPENAI_API_KEY DEVORG_RESTART_OWNER=night-watch nohup uv run dev-org work --loop --interval 60 >>"$LOG" 2>&1 </dev/null & record_loop_pid "$!")
    write_loop_code_state "started=$(git -C "$DEV_ORG_HOME" rev-parse HEAD 2>/dev/null || echo unknown)"
    log "loop started"
}

#: Start a fresh loop, but never over a live delivery. When a delivery session
#: (a follow/tmux process still carrying the ``devorg-t-GH-<n>`` tag) is
#: working, a restart must wait for it: starting a fresh loop while the
#: delivery is mid-work kills the engine session, leaves the branch dirty, and
#: the next attempt refuses to start over it — one more blocked issue (Dec
#: 2026: 383, 384, minutes apart). The wait is logged as its own event so the
#: morning report can say exactly "restart waited for GH-383"; the next round
#: retries the check once the live session has gone. A genuinely dead loop with
#: no live session restarts as before.
start_loop_without_stepping_on_live_delivery() {
    local live
    live=$(live_delivery_issue | paste -sd " " -)
    if [ -n "$live" ]; then
        log "restart waited for $live: delivery session live; not starting a fresh loop over it"
        return
    fi
    start_loop
}

#: A delivery that fails leaves a local branch/worktree with uncommitted work
#: (disk full, engine death). GitHub does not know about that branch, so the
#: loop keeps picking the issue and every delivery refuses "has uncommitted
#: work from an aborted delivery" — grinding with result:1 without progress
#: (Dec 2026). Instead of grinding silently, the watch asks
#: scripts/night-blockage.sh each round; that script detects a blockage
#: (disk, aborted branches, a run of failed deliveries) and writes a clear
#: BLOCKED notice with the exact resume commands, so the operator is told
#: loudly and can fix and resume easily. The detection lives in its own
#: script so the health cron, the morning report, and the regression tests
#: use the exact same check (no drift).
check_blockage() {
    local blocked=false
    if ! bash "$DEV_ORG_HOME/scripts/night-blockage.sh" "$@"; then
        blocked=true
    fi
    [ "$blocked" = false ]
}

# Rebase one PR's branch on origin/main in a throwaway clone. Never
# force-resolves: on a conflict the clone is discarded and the PR stays as it
# is (a documented blockage, matching dev-org's own rebase rule). The one
# exception (issue #598): a conflict that touches only CHANGELOG.md is an
# append-merge, not a real conflict — the watch resolves that one file itself
# with a CHANGELOG-aware union driver and lets the rebase continue, so a
# CHANGELOG-only conflict no longer blocks the night (Dec 2026: #581 and #592
# both sat DIRTY on such a conflict). Protection is scoped to the throwaway
# clone: the union driver is configured only inside ``$work``, so it never
# applies to protected-class files (those skip this path entirely in the
# merge pass) or to a manual rebase outside the watch. A conflict on any other
# file still fails the rebase, which is the documented blockage with its quiet
# window.
rebase_branch() {
    local branch="$1" sha="${2:-}" pr="${3:-}"
    local work="$WORKTREE_BASE/night-rebase-$branch"
    local driver="$SCRIPT_DIR/night-changelog-merge.sh"
    local marker="$work/.changelog-merged" rc
    rm -rf "$work"
    if ! git clone -q -b "$branch" "$REBASE_ORIGIN" "$work" 2>>"$LOG"; then
        return 1
    fi
    # Point the throwaway clone's CHANGELOG.md at the union driver through an
    # untracked .gitattributes (git reads it from the working tree), so a
    # rebase conflict that touches only CHANGELOG.md resolves itself and the
    # rebase continues. Everything else still fails the rebase below; the
    # driver touches ``$marker`` when it runs so the watch can log it.
    git -C "$work" config merge.changelog-union.driver "bash \"$driver\" %O %A %B"
    (cd "$work" \
        && git fetch -q origin main \
        && if [ -n "$sha" ]; then git reset -q --hard "$sha"; fi \
        && printf 'CHANGELOG.md merge=changelog-union\n' >.gitattributes \
        && CHANGELOG_MERGE_MARKER="$marker" GIT_MERGE_VERBOSITY=0 git rebase -q origin/main 2>>"$LOG") \
        && (cd "$work" && git push -q --force-with-lease origin "$branch" 2>>"$LOG" \
            && log "rebased $branch on main")
    rc=$?
    # The union driver resolving CHANGELOG.md is the whole point of #598: log
    # it so the morning report can say the watch merged the CHANGELOG itself.
    if [ "$rc" -eq 0 ] && [ -f "$marker" ]; then
        log "merged CHANGELOG for PR #$pr"
    fi
    rm -rf "$work"
    return $rc
}

#: The issue number a delivery branch belongs to ("devorg-t-GH-123-fix" → 123).
#: Empty when the branch does not follow the delivery shape.
branch_issue_number() {
    local branch="$1"
    case "$branch" in
        devorg-t-GH-*-fix) printf '%s' "${branch#devorg-t-GH-}" | sed 's/-fix$//' ;;
        *) printf '' ;;
    esac
}

#: Whether the issue named by a delivery branch was delivered within
#: FRESH_DELIVERY_S seconds, read from the loop's own trace. A PR whose
#: delivery just completed is fresh: its rebase conflict is a real,
#: current problem on finished work, not an old corpse — it must not be
#: frozen on the quiet list for half an hour (Dec 2026: #546, fresh
#: delivery 20:51, was quieted until 22:39 while nobody could act).
recently_delivered_branch() {
    local branch="$1" issue last_delivered ts epoch
    issue=$(branch_issue_number "$branch")
    [ -n "$issue" ] || return 1
    last_delivered=$(grep '"loop.delivered"' "$LOOP_EVENTS" 2>/dev/null | grep "\"$issue\"" | tail -1)
    [ -n "$last_delivered" ] || return 1
    ts=$(printf '%s' "$last_delivered" | sed -n 's/.*"occurred_at": *"\([^"]*\)".*/\1/p')
    [ -n "$ts" ] || return 1
    epoch=$(date -d "$ts" '+%s' 2>/dev/null)
    [ -n "$epoch" ] || return 1
    [ "$(( $(date '+%s') - epoch ))" -lt "${FRESH_DELIVERY_S:-1800}" ]
}

#: The loop's BoardLoop runs the merge pass itself each round (t-GH-462);
#: this watch no longer merges. The function stays as a no-op so the health
#: screen's "when did the merge pass last run" keeps a fresh timestamp from
#: the loop (the loop's own merge pass heartbeats the same file, see the
#: BoardLoop wiring), while the watch never merges a PR itself.
merge_owned_by_loop() {
    merge_heartbeat
}

merge_green_prs() {
    # Every open, non-draft PR without the partial/split labels. A PR that is
    # behind or dirty is rebased first so its checks rerun on latest main;
    # only a PR whose checks are all green and whose merge state is CLEAN is
    # merged, one at a time. A PR whose rebase fails (a conflict) is put on a
    # quiet list and not retried for CONFLICT_QUIET_S seconds, so the watch
    # does not hammer the same conflicted PR every round and fill the log.
    # ``max_rebases`` bounds how many clones are made in one call (the loop
    # passes 0 = unlimited; the cron health call passes a small number so it
    # always returns in time).
    local now quiet_until conflict_list retry_at
    local max_rebases="${1:-0}" rebases_done=0
    now=$(date +%s)
    # Every ``gh`` read and rebase runs under the bounded-timeout contract so
    # one hung child cannot stall the whole pass or the cycle (issue #580 AC4);
    # the longest call is reported on the heartbeat.
    for pr in $(bounded_child "pr-list" gh pr list -R "$REPO" --state open --json number,isDraft,labels \
        --jq '.[] | select(.isDraft|not) | select([.labels[].name] | index("partial") | not) | .number'); do
        # Protected class is merged only by the operator: a PR that changes
        # the specification or the protected surface waits even when green.
        # Check the PR's files once per round; a protected PR is logged once
        # and skipped, never rebased or merged (Dec 2026: the watch merged a
        # spec PR because this check was missing after a rig update).
        protected_files=$(bounded_child "pr-view-files" gh pr view "$pr" -R "$REPO" --json files \
            --jq '[.files[].path] | map(select(test("^(dev-org-specification\\.md$|spec/|suite/|generations/)"))) | join(",")')
        if [ -n "$protected_files" ]; then
            if ! grep -q "^$pr protected" "$CONFLICT_LIST" 2>/dev/null; then
                echo "$pr protected" >>"$CONFLICT_LIST"
                log "skip $pr: protected class ($protected_files); operator merges"
            fi
            # A protected PR is never merged by the watch, but it may be
            # rebased: keeping it fresh on main means the operator who
            # merges it finds a CLEAN PR instead of a BEHIND one (Dec
            # 2026: spec PRs repeatedly sat BEHIND and needed a manual
            # rebase before the operator could merge). The operator's
            # exclusive merge right is untouched — only merge is skipped
            # here, never the rebase.
            state=$(bounded_child "pr-view-state" gh pr view "$pr" -R "$REPO" --json mergeStateStatus,headRefName --jq '{s:.mergeStateStatus,b:.headRefName}')
            merge_state=$(printf '%s' "$state" | sed -n 's/.*"s": *"\([^"]*\)".*/\1/p')
            branch=$(printf '%s' "$state" | sed -n 's/.*"b": *"\([^"]*\)".*/\1/p')
            case "$merge_state" in
                BEHIND|DIRTY)
                    if bounded_child "rebase" rebase_branch "${branch}" "" "${pr}"; then
                        sed -i "/^$pr /d" "$CONFLICT_LIST" 2>/dev/null  # the conflict cleared
                        log "rebased protected $pr on main (operator still merges)"
                    else
                        quiet_until=$((now + CONFLICT_QUIET_S))
                        grep -q "^$pr " "$CONFLICT_LIST" 2>/dev/null || echo "$pr $quiet_until" >>"$CONFLICT_LIST"
                        log "PR #$pr (protected) rebase conflicted; quiet until $(date -d @"$quiet_until" '+%H:%M')"
                    fi
                    ;;
            esac
            continue
        fi
        # Skip a PR whose last rebase conflict is still fresh.
        retry_at=$(grep -E "^$pr " "$CONFLICT_LIST" 2>/dev/null | head -1 | awk '{print $2}')
        if [ -n "$retry_at" ] && [ "$now" -lt "$retry_at" ]; then
            continue
        fi
        state=$(bounded_child "pr-view-state" gh pr view "$pr" -R "$REPO" --json mergeStateStatus,headRefName --jq '{s:.mergeStateStatus,b:.headRefName}')
        merge_state=$(printf '%s' "$state" | sed -n 's/.*"s": *"\([^"]*\)".*/\1/p')
        branch=$(printf '%s' "$state" | sed -n 's/.*"b": *"\([^"]*\)".*/\1/p')
        case "$merge_state" in
            BEHIND|DIRTY)
                if [ "$max_rebases" -gt 0 ] && [ "$rebases_done" -ge "$max_rebases" ]; then
                    continue  # bound reached; leave the rest for the next call
                fi
                rebases_done=$((rebases_done + 1))
                if bounded_child "rebase" rebase_branch "${branch}" "" "${pr}"; then
                    sed -i "/^$pr /d" "$CONFLICT_LIST" 2>/dev/null  # the conflict cleared
                else
                    # A PR whose issue was just delivered is a fresh, done
                    # delivery blocked by a real conflict — it must not sit
                    # on the 30-minute quiet list as if it were dead work.
                    # Give it a short retry window and a loud log line so
                    # the tilsyn and the morning report can see it (Dec
                    # 2026: #546, fresh at 20:51, froze until 22:39).
                    if recently_delivered_branch "$branch"; then
                        quiet_until=$((now + FRESH_CONFLICT_QUIET_S))
                        grep -q "^$pr " "$CONFLICT_LIST" 2>/dev/null || echo "$pr $quiet_until" >>"$CONFLICT_LIST"
                        log "PR #$pr rebase conflicted (fresh delivery from #$(branch_issue_number "$branch")); retry in ${FRESH_CONFLICT_QUIET_S}s, needs attention"
                    else
                        quiet_until=$((now + CONFLICT_QUIET_S))
                        grep -q "^$pr " "$CONFLICT_LIST" 2>/dev/null || echo "$pr $quiet_until" >>"$CONFLICT_LIST"
                        log "PR #$pr rebase conflicted; quiet until $(date -d @"$quiet_until" '+%H:%M')"
                    fi
                fi
                continue
                ;;
        esac
        if bounded_child "pr-checks" gh pr checks "$pr" -R "$REPO" >/dev/null 2>&1 \
            && [ "$merge_state" = "CLEAN" ]; then
            bounded_child "pr-merge" gh pr merge "$pr" -R "$REPO" --rebase --delete-branch >>"$LOG" 2>&1 \
                && log "merged PR #$pr"
        fi
    done
    merge_heartbeat  # the pass ran: write the heartbeat (issue #580 AC1)
}

log "night watch up (interval ${INTERVAL}s)"
if [ "${1:-}" = "--health" ]; then
    # One-shot health check for a cron or an operator: restart the watch if
    # this invocation is running (i.e. the old one died), keep the loop
    # healthy, and report a one-line status. Rebase/merge is the main loop's
    # job: when a watch is already running this call only checks and reports,
    # so a cron health call never races the loop over the same PRs.
    watch_alive=false
    # The main loop runs without --health; this call itself carries --health,
    # so matching on "night-watch.sh" alone would match ourselves. Match the
    # bare loop invocation (no --health) to detect a real watch.
    if pgrep -f "bash scripts/night-watch.sh$" >/dev/null 2>&1; then
        watch_alive=true
    else
        log "watch was dead; this run takes over"
    fi
    # Advance the rig to the delivery pin (or origin/main when unpinned)
    # before the loop-health check, so a merged fix that arrived since the last
    # round is what ``loop_code_advanced`` measures when it decides whether to
    # restart. The advance and the restart are separate steps (t-GH-657). Then
    # the pin's own trial step runs before the loop-health check, so a trial
    # delivery never leaves the rig on unproven code for the health check to see
    # (t-GH-852).
    advance_rig
    pin_decision
    ensure_loop_healthy
    # gh must answer within a bound before any board read; a hang here is
    # self-healed (oauth_token from git-credentials) or written as a BLOCKED
    # notice, never absorbed (BC2).
    ensure_gh_healthy
    # The loop runs the merge pass itself (t-GH-462); the health call keeps
    # the merge-pass heartbeat fresh so the health screen still reads a live
    # "when did the merge pass last run" from the loop, never a merge.
    merge_owned_by_loop
    # The operator's window into the rig must also catch a merge pass that went
    # silent *while the watch is alive*: a wedged merge pass (a hung child, a
    # stuck process) would otherwise look healthy to everyone (issue #580
    # AC1/AC3). A silent pass with open PRs and no BLOCKED restarts the watch.
    if merge_pass_silent; then
        restart_running_watch "no merge pass in >${MERGE_SILENT_AFTER_S}s with open PRs"
    fi
    # A blockage (grinding, disk, aborted branches) must be visible to every
    # health call, not only the loop's own rounds — the health call is the
    # operator's 30-minute window into the rig.
    bounded_child "blockage" check_blockage || blocked=true
    # The store's daily backup also runs from a health call, so a night when
    # only the cron-driven check is up still backs the store up once a day
    # (t-GH-276); the date marker keeps it to once per calendar day. The weekly
    # backup check (ADR-DEV-046) runs the same way, bounded by its own interval.
    run_daily_backup
    run_weekly_backup_check

    now=$(date '+%H:%M')
    loop_pid=$(pgrep -f "$LOOP_PATTERN" | head -1 || echo dead)
    last_epoch=$(last_event_epoch)
    last=$( [ "$last_epoch" -gt 0 ] && date -d @"$last_epoch" '+%H:%M:%S' || echo none)
    merge_last=$(merge_last_pass_epoch)
    merge_last_txt=$( [ "$merge_last" -gt 0 ] && date -d @"$merge_last" '+%H:%M:%S' || echo none)
    gh_status="gh-ok"
    if gh_hung; then gh_status="gh-hung"; fi
    if [ "${blocked:-false}" = true ]; then
        printf '%s health: loop=%s last_event=%s merge_pass=%s %s BLOCKED (see %s)\n' "$now" "$loop_pid" "$last" "$merge_last_txt" "$gh_status" "$BLOCKED_FILE" >>"$LOG"
        echo "night-watch health: loop=$loop_pid last_event=$last merge_pass=$merge_last_txt gh=$gh_status BLOCKED (see $BLOCKED_FILE)"
    else
        printf '%s health: loop=%s last_event=%s merge_pass=%s %s\n' "$now" "$loop_pid" "$last" "$merge_last_txt" "$gh_status" >>"$LOG"
        echo "night-watch health: loop=$loop_pid last_event=$last merge_pass=$merge_last_txt gh=$gh_status"
    fi
    exit 0
fi
# From here every exit logs its reason and status (issue #1068). At startup, retire this generation
# if a newer cycler runs (issue #601), so only the surviving cycler reaches the cycle.
. "$SCRIPT_DIR/night-watch-last-word.sh" && install_watch_last_word
dedupe_watch
while true; do
    # Every cycle the generation dedup runs first (issue #601): a duplicate
    # generation is retired before it can touch the loop or the board, and once
    # the cycler has retired every other live generation exactly one process runs
    # the supervisory cycle. A script file replaced on disk re-execs cleanly so a
    # running watch never reads a changed file line-by-line.
    dedupe_watch
    re_exec_if_replaced
    # A disk block whose measure is back above its limit is lifted first (issue #1790).
    lift_measured_block
    # Advance the rig each round, never while BLOCKED and apart from the loop restart
    # (t-GH-657); the pin's trial step runs before the loop-health check (t-GH-852).
    advance_rig
    pin_decision
    ensure_loop_healthy
    # A merge pass fault-silent past the bound (while not blocked, with open
    # non-draft PRs) restarts the watch itself: silence is a fault the same
    # intervention fixes once, never a human's job again (issue #580 AC1/AC2).
    if merge_pass_silent; then
        watch_restart_self "no merge pass in >${MERGE_SILENT_AFTER_S}s with open PRs"
    fi
    # Keep gh reachable (probe, self-heal, or BLOCKED) before any board read
    # this round (BC2).
    ensure_gh_healthy
    # t-GH-462: the loop runs the merge pass and blockage check itself each
    # round; the watch only refreshes the merge-pass heartbeat so the health
    # screen's merge row stays live, and never merges a PR here.
    merge_owned_by_loop
    # The blockage check is one per-cycle child call under a bound, so a hung
    # night-blockage.sh child cannot stall the cycle silently (issue #580 AC4);
    # the longest call is on the heartbeat for the health screen.
    bounded_child "blockage" check_blockage
    # Keep the log bounded: a long night writes a lot, and the trim must keep
    # the same file so the loop's open fd keeps hitting the named log (t-GH-791).
    trim_log
    # The store's daily backup: once a day, guarded by its date marker so a
    # restarted watch does not rerun it the same day (t-GH-276). The weekly
    # backup check (ADR-DEV-046) runs at most once a week, bounded by its own
    # interval marker so a restarted watch does not rerun it within the week.
    run_daily_backup
    run_weekly_backup_check
    sleep "$INTERVAL"
done
