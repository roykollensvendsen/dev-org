# Leftover delivery tags (issue #1220), sourced by scripts/night-watch.sh.
#
# A process whose command line carries a `t-GH-<n>` tag shows a live delivery
# only if the running loop started it. On 16 December a tmux server started on
# 12 December for issue #407 still carried `DEV-ORG t-GH-407`, and the watch
# held the code-advance restart for it 147 times. A tag process older than the
# running loop cannot belong to it: it is a leftover, logged once and no
# longer counted. The watch never kills it (AGENTS.md: never touch tmux).
#
# Expects the caller's `log` function and LOOP_PATTERN.

#: Where the leftover pids already logged are kept, so each is logged once.
LEFTOVER_SEEN="${LEFTOVER_SEEN:-$HOME/.config/dev-org/night-watch-leftovers}"

#: Seconds since a process started, or empty when it cannot be read.
process_age_s() {
    ps -o etimes= -p "$1" 2>/dev/null | tr -d ' '
}

#: The issues the tag processes started after the running loop belong to, one
#: `GH-<n>` per line. Older tag processes are reported once as leftovers.
live_tag_issues() {
    local loop_pid loop_age pid cmd age issue
    loop_pid=$(pgrep -o -f "$LOOP_PATTERN" 2>/dev/null)
    loop_age=$(process_age_s "$loop_pid")
    {
        pgrep -af "dev-org follow.*--cursor devorg-t-GH-" 2>/dev/null
        pgrep -af "DEV-ORG t-GH-[0-9]" 2>/dev/null
    } | while read -r pid cmd; do
        issue=$(printf '%s' "$cmd" | grep -o "GH-[0-9][0-9]*" | head -1)
        [ -n "$issue" ] || continue
        age=$(process_age_s "$pid")
        if [ -n "$loop_age" ] && [ -n "$age" ] && [ "$age" -gt "$loop_age" ]; then
            note_leftover "$pid" "${issue#GH-}"
            continue
        fi
        printf '%s\n' "$issue"
    done | sort -u
}

#: Log a leftover tag process the first time it is seen; never kill it.
note_leftover() {
    grep -qx "$1" "$LEFTOVER_SEEN" 2>/dev/null && return 0
    mkdir -p "$(dirname "$LEFTOVER_SEEN")" 2>/dev/null
    printf '%s\n' "$1" >>"$LEFTOVER_SEEN"
    log "leftover tag process $1 for #$2 ignored"
}
