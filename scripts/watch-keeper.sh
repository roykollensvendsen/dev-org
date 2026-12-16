#!/usr/bin/env bash
# The night watch's keeper (issue #1068).
#
# The night watch (scripts/night-watch.sh) restarts the delivery loop when it
# stops, but nothing restarted the watch itself: on 15 December it died between
# 23.06 and 23.36, the loop stopped for a planned restart at 23.11, and four
# lanes stood idle until a person started the watch by hand. The keeper sits
# outside the watch. A systemd user timer runs it every few minutes; each run
# checks that one night watch is alive in the rig's folder and starts one if
# none is, writing the start, with its time, to the watch's own log so a morning
# reader can count how often the watch died (`grep -c 'watch-keeper: started'`).
#
#   bash scripts/watch-keeper.sh             check once, start a watch if none runs
#   bash scripts/watch-keeper.sh --install   write and enable the systemd user timer
#
# A file at $WATCH_KEEPER_OFF (default ~/.config/dev-org/night-watch.off) pauses
# the keeper, for an operator who stops the watch on purpose.
set -u

CONFIG_DIR="${DEV_ORG_CONFIG_DIR:-$HOME/.config/dev-org}"
LOG="${NIGHT_WATCH_LOG:-$CONFIG_DIR/night-watch.log}"
#: The rig's checkout: the watch runs from here, and only a watch whose working
#: folder is this one counts (the test suite runs copies of the watch elsewhere).
DEV_ORG_HOME="${DEV_ORG_HOME:-/home/roy/dev-org}"
#: The bare watch invocation, the same pattern the watch elects its cycler by.
NIGHT_WATCH_PATTERN="${NIGHT_WATCH_PATTERN:-^bash [^ ]*scripts/night-watch\.sh$}"
OFF_FILE="${WATCH_KEEPER_OFF:-$CONFIG_DIR/night-watch.off}"
#: How often the timer runs the keeper, in systemd's time syntax.
KEEPER_EVERY="${WATCH_KEEPER_EVERY:-3min}"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SYSTEMCTL="${WATCH_KEEPER_SYSTEMCTL:-systemctl}"

log() {
    mkdir -p "$(dirname "$LOG")"
    printf '%s %s\n' "$(date '+%H:%M:%S')" "$*" >>"$LOG"
}

#: The pids of live night watches running in the rig's folder, one per line.
live_watches() {
    local pid here
    here=$(cd "$DEV_ORG_HOME" 2>/dev/null && pwd -P) || return 0
    for pid in $(pgrep -f "$NIGHT_WATCH_PATTERN" 2>/dev/null); do
        [ "$(readlink "/proc/$pid/cwd" 2>/dev/null)" = "$here" ] && printf '%s\n' "$pid"
    done
}

#: Start a night watch detached from the keeper, in its own session, and log
#: the start with its time and the new pid.
start_watch() {
    local pid
    pid=$(cd "$DEV_ORG_HOME" || exit 1
        PATH="$HOME/.local/bin:$PATH" setsid nohup bash scripts/night-watch.sh >>"$LOG" 2>&1 </dev/null &
        echo $!)
    log "watch-keeper: started the night watch (none was running; pid $pid) on $(date '+%Y-%m-%d')"
}

#: One check: start a watch when none is alive, otherwise stay silent.
keep() {
    if [ -e "$OFF_FILE" ]; then
        return 0
    fi
    if [ -z "$(live_watches)" ]; then
        start_watch
    fi
}

#: Write the timer and its service as systemd user units and enable the timer.
#: KillMode=process keeps the started watch alive when the one-shot run ends.
install_timer() {
    local self
    self=$(readlink -f "${BASH_SOURCE[0]}")
    mkdir -p "$UNIT_DIR"
    cat >"$UNIT_DIR/dev-org-watch-keeper.service" <<EOF
[Unit]
Description=dev-org: start the night watch when none is running (issue #1068)

[Service]
Type=oneshot
KillMode=process
Environment=DEV_ORG_HOME=$DEV_ORG_HOME
ExecStart=/usr/bin/env bash $self
EOF
    cat >"$UNIT_DIR/dev-org-watch-keeper.timer" <<EOF
[Unit]
Description=dev-org: check the night watch every $KEEPER_EVERY (issue #1068)

[Timer]
OnBootSec=$KEEPER_EVERY
OnUnitActiveSec=$KEEPER_EVERY

[Install]
WantedBy=timers.target
EOF
    "$SYSTEMCTL" --user daemon-reload
    "$SYSTEMCTL" --user enable --now dev-org-watch-keeper.timer
}

case "${1:-}" in
    --install) install_timer ;;
    "") keep ;;
    *) echo "usage: $0 [--install]" >&2; exit 2 ;;
esac
