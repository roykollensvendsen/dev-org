# The night watch's last word (issue #1068), sourced by scripts/night-watch.sh.
#
# On 15 December the watch died between 23.06 and 23.36 and left no line in its
# log, so nobody could say why or when. Once installed, every exit of the watch
# writes one closing line to the watch log with the reason and the exit status:
# a plain exit, an error under `set -u`, or a signal the shell can trap (TERM,
# INT, HUP, QUIT). SIGKILL cannot be trapped; the watch keeper
# (scripts/watch-keeper.sh) then still notes the death when it starts a new one.
#
# Expects the caller's `log` function. A path that exits on purpose sets
# WATCH_EXIT_REASON first, so the closing line names it.

WATCH_EXIT_REASON="${WATCH_EXIT_REASON:-}"

#: The closing line, written once from the EXIT trap with the status the shell
#: is leaving with.
watch_last_word() {
    local status=$?
    log "night watch exiting: ${WATCH_EXIT_REASON:-ended without a stated reason} (exit status $status)"
}

#: A trapped signal: name it as the reason and leave with the usual 128+N
#: status, which runs the EXIT trap and so the closing line.
watch_on_signal() {
    WATCH_EXIT_REASON="killed by SIG$1"
    exit $((128 + $2))
}

#: Install the traps. Called only by the long-running watch, never by a
#: one-shot `--health` call, so the log's closing lines count real deaths.
install_watch_last_word() {
    trap watch_last_word EXIT
    trap 'watch_on_signal TERM 15' TERM
    trap 'watch_on_signal INT 2' INT
    trap 'watch_on_signal HUP 1' HUP
    trap 'watch_on_signal QUIT 3' QUIT
}
