"""Protected classes: some changes wait for the operator (DEL-R22).

A change in a protected class is never merged by dev-org alone. The classes
are named here once, the project names their paths in its settings, and the
merge decision asks this module two questions: which classes does a change
touch, and is it the one exception that may merge as ``status_only``?

The exception (GEN-R18, GIT-R23) is narrow: a change that only turns a rule
or an example from ``target`` to ``built``, removes the ``Today:`` sentence
that status ends, rewrites a not-run marker's reason, or names the proof --
together with the test that proves it, present on the branch and passing.
Everything else in the specification waits for ``dev-org approve``.

This is policy, so it lives in the core and knows nothing of GitHub, git, or
an engine (ADR-DEV-011). The caller supplies the changed paths and patches
it already read, and the tests it already ran.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Container
    from pathlib import Path

#: The six protected classes (DEL-R22), in the order the vocabulary names them.
PROTECTED_CLASSES: tuple[str, ...] = (
    "specification",
    "merging",
    "permissions",
    "secrets",
    "ci",
    "supervision",
)

#: A test named in a proof line, as ``tests/path.py::test_name``.
_NAMED_TEST = re.compile(r"(tests/[\w./-]+\.py::[\w\[\]-]+)")


def overlaps(first: str, second: str) -> bool:
    """Whether two path entries name the same place.

    Two entries overlap when both name one path, or one names a directory
    that holds a path of the other (the rule of BOARD-R16). Entries are
    repository-relative and use ``/``.
    """
    a = first.strip("/")
    b = second.strip("/")
    if not a or not b:
        return False
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


@dataclass(frozen=True)
class ProtectedPaths:
    """The project's protected paths, one tuple per class.

    A class with no paths protects nothing; the settings are the authority,
    and this value never invents a path. ``class_of`` returns the first
    class (in :data:`PROTECTED_CLASSES` order) whose path holds the path.
    """

    by_class: Mapping[str, tuple[str, ...]]

    def class_of(self, path: str) -> str | None:
        """The protected class that holds ``path``, or None."""
        for name in PROTECTED_CLASSES:
            if any(overlaps(path, entry) for entry in self.by_class.get(name, ())):
                return name
        return None

    def classes_for(self, paths: Sequence[str]) -> frozenset[str]:
        """Every protected class the changed ``paths`` touch."""
        return frozenset(name for path in paths if (name := self.class_of(path)) is not None)


def paths_from_settings(settings: Mapping[str, object]) -> ProtectedPaths:
    """Read the ``[protected]`` table: class name -> path or list of paths.

    An unknown class name is refused rather than ignored: a typo must not
    silently unprotect a path. A missing table protects nothing, and the
    caller decides whether that is acceptable.
    """
    table = settings.get("protected")
    by_class: dict[str, tuple[str, ...]] = {}
    if not isinstance(table, Mapping):
        return ProtectedPaths(by_class)
    for name, raw in table.items():
        key = str(name)
        if key not in PROTECTED_CLASSES:
            msg = f"unknown protected class {key!r}; expected one of {', '.join(PROTECTED_CLASSES)}"
            raise ValueError(msg)
        values = [raw] if isinstance(raw, str) else list(raw) if isinstance(raw, Sequence) else []
        by_class[key] = tuple(str(value) for value in values if str(value))
    return ProtectedPaths(by_class)


def load_protected_paths(config_path: Path) -> ProtectedPaths:
    """Read the protected paths from a project's ``config.toml``, if any.

    A missing or unreadable file protects nothing; an unreadable file is the
    caller's to report. The ``[protected]`` table is the only thing read.
    """
    try:
        with config_path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return ProtectedPaths({})
    return paths_from_settings(data)


def status_only(  # noqa: C901, PLR0911, PLR0912 - the exception is a flat list of allowed line shapes
    patches: Mapping[str, str],
    *,
    protected: ProtectedPaths,
    tests_on_branch: Container[str],
    passing_tests: Container[str],
) -> bool:
    """Whether a change is only a status move with its proof (GIT-R23).

    ``patches`` maps each changed path to its unified patch. Every path must
    be in the ``specification`` class, and every changed line must be one of
    the allowed shapes: a ``target`` line turning into the same line with
    ``built``, a removed ``Today:`` sentence, a not-run marker's reason, or a
    proof line naming a test. Every named test must be on the branch and
    passing. Anything else is False -- the conservative answer, so a change
    that is not provably a status move waits for the operator.
    """
    if not patches:
        return False
    if any(protected.class_of(path) != "specification" for path in patches):
        return False
    named: set[str] = set()
    built_pending: list[str] = []
    for patch in patches.values():
        in_marker = False
        in_today = False
        for line in patch.splitlines():
            if line.startswith(("+++", "---", "@@")):
                continue
            if not line.startswith(("+", "-")):
                in_today = False
                continue
            marker_before = in_marker
            if "<!--" in line and "-->" not in line:
                in_marker = True
            elif "-->" in line:
                in_marker = False
            text = line[1:]
            if line.startswith("-"):
                if text.strip().startswith("Today:") or (in_today and not text.strip().startswith("**")):
                    in_today = True
                    continue
                if "`target`" in text:
                    built_pending.append(text.replace("`target`", "`built`"))
                    continue
                if marker_before or in_marker or "<!--" in text:
                    continue
                return False
            # added line
            in_today = False
            stripped = text.strip()
            if marker_before or in_marker or "<!--" in text:
                continue
            if built_pending and text == built_pending[0]:
                built_pending.pop(0)
                for match in _NAMED_TEST.findall(text):
                    named.add(match)
                continue
            if stripped.startswith(("Proof:", "proof:")):
                named.update(_NAMED_TEST.findall(text))
                continue
            return False
    if built_pending:
        return False
    # GIT-R23: a status move must carry its proof — at least one named test,
    # and every named test both on the branch and passing. A move with no
    # named test is the conservative answer: it waits for the operator.
    if not named:
        return False
    return all(test in tests_on_branch and test in passing_tests for test in named)


__all__ = [
    "PROTECTED_CLASSES",
    "ProtectedPaths",
    "load_protected_paths",
    "overlaps",
    "paths_from_settings",
    "status_only",
]
