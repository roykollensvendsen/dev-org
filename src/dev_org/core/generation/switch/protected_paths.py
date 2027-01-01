"""What a candidate never changes: the protected class, matched by its paths.

GEN-R18: a candidate never changes what it is judged by — the suite, the
runner, the reference project, the task set and the scorecard's measures.
They are part of the specification, a protected class. GEN-R46 fixes that
class's paths in every repository of dev-org itself: ``dev-org-specification.md``,
``spec/**``, ``suite/**`` and ``generations/**``. A project names the paths of
each protected class in its settings under the class's short name, as DEL-E16
shows; a class's patterns use ``*`` within one folder and ``**`` across
folders.

DEL-R22: a pull request that changes something in a protected class must wait
for the operator. That is enforced before a build starts, in the parent's own
repository and in the new one (GEN-R46). The record's ``Kept apart`` line says
whether that holds by force or only by telling the engine (GEN-R16).

This module owns the class's shape and the matching of a changed path against
it. It knows no Git and no pull requests — the caller names the changed paths
and asks who owns each, or whether any change lands in a protected class.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The ``specification`` class's paths in every repository of dev-org (GEN-R46).
SPECIFICATION_PATHS: tuple[str, ...] = (
    "dev-org-specification.md",
    "spec/**",
    "suite/**",
    "generations/**",
)

#: The settle words of the record's ``Kept apart`` body line (GEN-R16).
KEPT_APART_ENFORCED = "enforced"
KEPT_APART_TOLD_ONLY = "told_only"
KEPT_APART_WORDS = (KEPT_APART_ENFORCED, KEPT_APART_TOLD_ONLY)

#: The default protected classes of dev-org's own repository: what a build
#: must not let a candidate change, as GEN-R46 names them.
_DEFAULT_CLASSES: dict[str, tuple[str, ...]] = {
    "specification": SPECIFICATION_PATHS,
}


def pattern_matches(pattern: str, path: str) -> bool:
    """Whether a repository path matches a protected-class pattern of DEL-E16.

    DEL-R22, DEL-E16: a pattern is a path from the top of the repository; ``*``
    matches within one folder and ``**`` across folders. A relative path is
    matched from the repository root, so a change in ``spec/generations.md``
    matches ``spec/**`` but ``generations/**`` does not match it, and the
    top-level ``dev-org-specification.md`` matches its literal name only.
    """
    normalized = path
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.lstrip("/")
    pattern_for = _translate(pattern)
    return pattern_for.match(normalized) is not None


def _translate(pattern: str) -> re.Pattern[str]:
    """One protected-class pattern as a compiled regex over the whole path.

    ``**`` crosses folders; ``*`` stays within one. Leading ``/`` and a
    ``./`` prefix mean the repository root and are dropped before matching, so
    ``spec/**`` matches ``spec/generations.md`` but not ``spec`` alone.
    """
    chunks = pattern.lstrip("/").split("/")
    regex = ""
    for index, chunk in enumerate(chunks):
        last = index == len(chunks) - 1
        if chunk == "**" and not last:
            # ``**/`` is zero or more whole folders, so ``**/name`` also matches
            # ``name`` at the top and ``a/**/b`` also matches ``a/b``.
            regex += "(?:[^/]+/)*"
            continue
        if chunk == "**":
            part = "(?:[^/]+/)*[^/]*"
        elif "*" in chunk:
            part = _star_chunk(chunk)
        else:
            part = re.escape(chunk)
        regex += part if last else part + "/"
    return re.compile(rf"\A{regex}\Z")


def _star_chunk(chunk: str) -> str:
    """One folder's ``*`` as a regex that stays within the folder (DEL-E16).

    ``fnmatch`` makes ``*`` match a ``/`` too, and wraps each pattern in a
    trailing end-anchor, neither of which fits a pattern glued back together
    with ``/``. Escaping everything but the ``*`` keeps ``*`` as "any run of
    non-slash characters", so it cannot cross the folder boundary.
    """
    parts = chunk.split("*")
    return "[^/]*".join(re.escape(part) for part in parts)


def class_of(path: str, classes: Mapping[str, object] | None = None) -> list[str]:
    """The protected classes a changed path belongs to, in class order.

    For dev-org's own repository the ``specification`` class covers the paths
    of GEN-R46; a caller may hand a different mapping (the settings of DEL-E16)
    and the same matching applies. An empty list means the path is in no
    protected class, so DEL-R22 does not hold it.
    """
    table = classes if classes is not None else _DEFAULT_CLASSES
    result: list[str] = []
    for name, patterns in table_items(table):
        if any(pattern_matches(pattern, path) for pattern in patterns):
            result.append(name)
    return result


def table_items(classes: Mapping[str, object]) -> list[tuple[str, tuple[str, ...]]]:
    """One per class of a settings mapping: the name and its patterns."""
    items: list[tuple[str, tuple[str, ...]]] = []
    for name, value in classes.items():
        patterns = tuple(str(item) for item in value) if isinstance(value, (list, tuple)) else ()
        items.append((name, patterns))
    return items


def is_protected(path: str, classes: Mapping[str, object] | None = None) -> bool:
    """Whether a repository path lands in a protected class (DEL-R22).

    A path in one or more of the classes waits for the operator when a pull
    request changes it. The single exception — a status-only change to the
    specification (GEN-R15, GIT-R23) — is the caller's to tell from the diff;
    this function only names owner.
    """
    return bool(class_of(path, classes))


def protected_classes_for(paths: Sequence[str], classes: Mapping[str, object] | None = None) -> list[str]:
    """The protected class names a set of changed paths lands in, class order.

    DEL-R22 names the class in its refusal; the merge gate needs the name to
    decide whether the operator granted that class autonomous merging
    (2026-12-12, DEV_ORG_AUTONOMOUS_MERGE). Deduplicated, in the order the
    first matching path of each class appears in ``paths``.
    """
    seen: list[str] = []
    for path in paths:
        for name in class_of(path, classes):
            if name not in seen:
                seen.append(name)
    return seen


def any_protected(paths: Sequence[str], classes: Mapping[str, object] | None = None) -> list[str]:
    """The paths of ``paths`` that land in a protected class, in the given order.

    A pull request that changes any of these must wait for the operator
    (DEL-R22). The list keeps the caller's order, so the first protected path
    is the one a refusal names in its evidence.
    """
    return [path for path in paths if is_protected(path, classes)]


#: A hunk header's line numbers, which a rebase onto a moved main shifts without changing the change.
_HUNK_HEADER = re.compile(r"^@@ [^@]* @@", re.MULTILINE)


def protected_changes_digest(changes: Sequence[object], classes: Mapping[str, object] | None = None) -> str:
    """A fingerprint of a pull request's own changes to its protected files (DEL-R22).

    ``changes`` are GitHub's changed-file entries: ``filename``, ``status`` and
    ``patch`` (or the blob ``sha`` when no patch is shown). Hunk line numbers
    are dropped, so a rebase that changes none of the protected changes gives
    the same fingerprint; any edit to a protected file gives another. Empty
    when no protected file is changed or an entry cannot be read.
    """
    parts: list[str] = []
    for change in changes:
        if not isinstance(change, Mapping):
            return ""
        name = str(change.get("filename") or "")
        if is_protected(name, classes):
            parts.append(_change_part(name, change))
    if not parts:
        return ""
    return hashlib.sha256("\n\0\n".join(sorted(parts)).encode("utf-8")).hexdigest()


def _change_part(name: str, change: Mapping[str, object]) -> str:
    """One protected file's path, status and patch without hunk line numbers (or its blob)."""
    patch = str(change.get("patch") or "")
    body = _HUNK_HEADER.sub("@@", patch) if patch else f"blob {change.get('sha') or ''}"
    return f"{name}\0{change.get('status') or ''}\0{body}"


def kept_apart_word(*, enforced: bool) -> str:
    """The record's ``Kept apart`` word: whether protection holds by force or only by telling.

    GEN-R16, GEN-R46: until a container exists, dev-org only tells the engine
    to read the new repository, so the runner and the old source are kept
    apart by force only when the parent runs them outside the candidate's
    reach. ``enforced`` and ``told_only`` are the two stable words the record
    and the spec share.
    """
    return KEPT_APART_ENFORCED if enforced else KEPT_APART_TOLD_ONLY
