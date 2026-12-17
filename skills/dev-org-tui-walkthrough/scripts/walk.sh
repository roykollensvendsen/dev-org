#!/usr/bin/env bash
# Start `dev-org top` in a tmux server of its own, so the walk never touches
# the loop's tmux. Usage: walk.sh start COLUMNS ROWS | keys KEY... | shot NAME COLUMNS | size COLUMNS ROWS | stop
# Pictures and captures go to $WALK_DIR (default: ./walk).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
dir="${WALK_DIR:-walk}"
mkdir -p "$dir"
t=(tmux -L dev-org-ux-walk)
case "$1" in
  start)
    "${t[@]}" new-session -d -s walk -x "$2" -y "$3" "dev-org top"
    started=$(date +%s.%N)
    until "${t[@]}" capture-pane -p -t walk | grep -q '[A-Za-z]\{4\}'; do sleep 0.2; done
    echo "first text after $(echo "$(date +%s.%N) - $started" | bc) s" ;;
  keys) shift; "${t[@]}" send-keys -t walk "$@"; sleep 1.2 ;;
  shot)
    "${t[@]}" capture-pane -e -p -t walk > "$dir/$2.ans"
    python "$here/shot.py" "$dir/$2.ans" "$dir/$2.png" "$3" "$2"
    echo "$dir/$2.png" ;;
  size) "${t[@]}" resize-window -t walk -x "$2" -y "$3"; sleep 1.2 ;;
  stop) "${t[@]}" kill-server ;;
esac
