# shellcheck shell=bash
# Sourced by scripts/night-watch.sh: each loop the watch starts gets the
# settings file's current values, not those from when the watch started
# (issue #3083).
#
# On 22 December the owner's switch for paid runs was written to the file while
# the watch had been up for 6.8 days. The next loop came up without it, and
# nothing said so. Uses the watch's ``log``.

#: The rig-local settings file, the one the watch itself reads when it starts.
watch_env_file() {
    printf '%s' "${NIGHT_WATCH_ENV:-$HOME/.config/dev-org/night-watch.env}"
}

#: The names the settings file sets now, one per line.
watch_env_names() {
    sed -nE 's/^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=.*/\2/p' "$(watch_env_file)" 2>/dev/null
}

#: Every name the file has set in this watch or in the one it re-executed from.
#: A setting deleted from the file is still exported by the watch, so without
#: this list a deleted switch would stay on in each new loop.
NIGHT_WATCH_ENV_NAMES="$({ printf '%s\n' ${NIGHT_WATCH_ENV_NAMES:-}; watch_env_names; } | sort -u | paste -sd ' ' -)"
export NIGHT_WATCH_ENV_NAMES

#: Read the settings file again and log which file it was and when it was last
#: changed. Call it only in the subshell that becomes the loop: the watch keeps
#: the paths it started with, so it never changes rig or log halfway.
read_loop_env() {
    local file name current
    file="$(watch_env_file)"
    current=" $(watch_env_names | paste -sd ' ' -) "
    for name in $NIGHT_WATCH_ENV_NAMES; do
        case "$name" in PATH | HOME) continue ;; esac  # no loop can start without these
        case "$current" in *" $name "*) ;; *) unset "$name" ;; esac
    done
    if [ ! -f "$file" ]; then
        log "loop settings: no file at $file"
        return 0
    fi
    log "loop settings read from $file, last changed $(date -r "$file" '+%Y-%m-%d %H:%M:%S')"
    set +u  # a setting naming an unset variable must not stop the loop from starting
    set -a
    # shellcheck source=/dev/null
    . "$file"
    set +a
}
