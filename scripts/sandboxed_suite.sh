#!/usr/bin/env bash
# Run the test suite in a mount sandbox (issue #5280, DEL-R38).
#
# The operator's two dev-org folders, ~/.config/dev-org/ and
# ~/.local/state/dev-org/, are mounted read-only with bwrap, so a write any
# test or its child process makes there (Python, git or a shell script alike)
# fails at once with "Read-only file system" and the path it tried. The rest of
# the machine stays as it is, and the working copy is mounted back writable,
# since a delivery's working copy sits inside the state folder.
#
# Usage: scripts/sandboxed_suite.sh [pytest arguments...]
# Exits 3 with "bwrap is not installed" when bwrap is missing.
#
# SANDBOX_COMMAND is a seam for the regression test: when set, it is run with
# ``bash -c`` inside the sandbox, with the arguments as "$@", in place of
# pytest.

set -euo pipefail

if ! command -v bwrap >/dev/null 2>&1; then
    echo "bwrap is not installed" >&2
    exit 3
fi

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
folders=("$HOME/.config/dev-org" "$HOME/.local/state/dev-org")
mounts=(--dev-bind / /)
for folder in "${folders[@]}"; do
    mkdir -p "$folder"
    mounts+=(--ro-bind "$folder" "$folder")
done
mounts+=(--bind "$repo" "$repo")
# A folder inside the working copy (a test's pretend home there) would be
# made writable again by the line above, so it is mounted read-only once more.
for folder in "${folders[@]}"; do
    if [[ "$folder" == "$repo"/* ]]; then
        mounts+=(--ro-bind "$folder" "$folder")
    fi
done

cd "$repo"
if [[ -n "${SANDBOX_COMMAND:-}" ]]; then
    exec bwrap "${mounts[@]}" -- bash -c "$SANDBOX_COMMAND" sandboxed_suite "$@"
fi
exec bwrap "${mounts[@]}" -- uv run pytest "$@"
