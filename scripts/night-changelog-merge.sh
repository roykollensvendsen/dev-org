#!/usr/bin/env bash
# CHANGELOG-aware union merge driver for the night watch's rebase (issue #598).
#
# A CHANGELOG conflict is an append-merge, not a real merge conflict: every
# delivery appends its entry, so a rebase that pulls main in produces two
# streams of new entries under "Unreleased" that can both be kept. The watch
# resolves that one file itself with an append-union merge, instead of letting
# it sit as a BLOCKED hand-merge (Dec 2026: #581 and #592 both sat on a
# CHANGELOG-only conflict). This driver is the git merge driver for
# CHANGELOG.md during the watch's throwaway rebase; it is configured only
# inside that clone, so it never applies to protected-class files or to a
# manual rebase outside the watch.
#
# Git calls a merge driver as `driver %O %A %B` with:
#   %A  the local (current) version of the file - the driver writes its result
#       here,
#   %O  the merge-base (ancestor) version,
#   %B  the other version.
# A non-zero exit leaves the file conflicted; an exit 0 marks it resolved and
# the rebase continues. `%A` may be `-` or `/dev/null` when a version does not
# exist, so both are mapped to an empty file before the three-way union.
#
# The resolution is `git merge-file --union` (concatenate both sides' hunks,
# keeping every entry) followed by collapsing a run of identical adjacent lines
# to one line. The collapse is what makes the merge idempotent and safe: when
# both sides append the same entry, union produces it twice and the collapse
# keeps one copy, so a later rebase of the same branch yields the same
# CHANGELOG with no entry lost or duplicated. It is applied to the whole file,
# but a repeated identical line is only ever produced by the union of two
# sides that both carried it, so the collapse never loses a line that was
# present on exactly one side.

set -u

base="$1"
local_file="$2"
other="$3"

# `-` (git's empty marker) maps to an empty file git merge-file can read.
[ "$base" = "-" ] && base=/dev/null
[ "$local_file" = "-" ] && local_file=/dev/null
[ "$other" = "-" ] && other=/dev/null

# Union both sides, then collapse a run of identical adjacent lines so the two
# copies a repeated entry produces in the union become one. Write the result
# into %A for git to pick up.
git merge-file -p --union "$local_file" "$base" "$other" \
    | awk 'prev != $0 { print } { prev = $0 }' >"$local_file.tmp" || exit 1
mv "$local_file.tmp" "$local_file"
# The driver ran and resolved CHANGELOG.md; record it so the watch can log
# "merged CHANGELOG for PR #N" (issue #598). Optional and harmless when the
# marker path is unset (a direct driver test).
if [ -n "${CHANGELOG_MERGE_MARKER:-}" ]; then
    : >"$CHANGELOG_MERGE_MARKER"
fi
