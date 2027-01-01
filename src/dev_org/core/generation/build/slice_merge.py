"""Slice merge: decide whether a build slice's pull request may merge.

The build goes slice by slice (GEN-R15). Each slice names, in its criteria,
the rules and examples it builds, and is merged only when they pass as
tests. The same pull request turns their status to ``built``, adds the
tests that prove them, and changes nothing else in the specification. This
is the one change to the specification that does not wait for the owner
(GEN-R18); the merge rule is ``status_only`` in the table of GIT-R23.

This module is that decision and nothing else. It takes a pull request's
change to files of the ``specification`` protected class -- each changed
line, read at the adapter edge -- and decides whether the change may merge
by the exception, or waits for the owner. It is pure and textual: the
caller reads the diff and the check results, and this module says what the
change is. It never names an adapter (ADR-DEV-011, ADR-DEV-012).

A ``status_only`` change holds when each changed line under the
``specification`` paths only does one of the four things GEN-R15 names:

- turns ``target`` into ``built`` on a rule or example line;
- removes the ``Today:`` sentence that status ends;
- rewrites the reason of an example's ``not run`` marker (the marker stays);
- names the proof (a ``Proof:`` line).

Each test the change names must exist on the branch and pass in its checks.
Any other change to the specification waits for ``dev-org approve``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from dev_org.core.generation.switch.protected_paths import SPECIFICATION_PATHS, is_protected

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: A rule or example status line: ``**<ID>** `target|built` <words>``.
RULE_OR_EXAMPLE_LINE = re.compile(r"^\*\*([A-Z]{2,6}-[RE]\d+)\*\* `(target|built)`")
#: The hidden marker that stands above an example's fence (vocabulary page).
NOT_RUN_MARKER = re.compile(r"^<!-- not run: ")
#: A line that names the proof of a built rule (vocabulary page).
PROOF_LINE = re.compile(r"^Proof: ")
#: A ``Today:`` sentence, which a status ends and a ``built`` status removes.
TODAY_LINE = re.compile(r"^Today:")
#: The permitted turns of one rule's status, old and new, and the kind of each.
_STATUS_TURNS = {("target", "built"): "target_to_built", ("built", "built"): "proof_added"}

#: The paths a candidate's ``specification`` protected class covers (GEN-E16).
#: The canonical list lives in :mod:`dev_org.core.protected_paths`, which
#: also decides whether a path is in the class (GEN-R46, DEL-R22).

#: The merge rule for a change that only marks rules and examples built.
STATUS_ONLY_RULE = "status_only"


class SliceMergeKind(StrEnum):
    """What a change to the specification is (GEN-R15, DEL-R22, GIT-R23)."""

    STATUS_ONLY = "status_only"
    PROTECTED = "protected"


@dataclass(frozen=True)
class LineChange:
    """One changed line of a specification file.

    ``replacement`` is a line that became another (old removed, new added),
    which is how the four status changes of GEN-R15 most often appear; a
    pure removal has ``old=None`` and a pure addition has ``new=None``. A
    caller that reads a unified diff should pair a removed line with the
    added line that took its place into one ``replacement``.
    """

    path: str
    old: str | None = None
    new: str | None = None

    @property
    def is_replacement(self) -> bool:
        """Whether this change replaced a line with another (old and new)."""
        return self.old is not None and self.new is not None

    @property
    def is_removal(self) -> bool:
        """Whether this change removed a line and added none."""
        return self.old is not None and self.new is None

    @property
    def is_addition(self) -> bool:
        """Whether this change added a line and removed none."""
        return self.new is not None and self.old is None


@dataclass(frozen=True)
class SliceMerge:
    """The merge decision for one build slice's pull request.

    ``kind`` is ``status_only`` when the change may merge by the exception of
    GEN-R15; any other change to the specification is ``protected`` and waits
    for the owner. ``reason`` says, in one sentence, what dev-org decided.
    ``concerns`` list every rule or test that makes the change unclear --
    prose it changed, a ``built`` turn that was not really a target->built
    rewrite, or a test it names that is not on the branch or does not pass.
    """

    kind: SliceMergeKind
    status_only: bool
    reason: str
    concerns: tuple[str, ...]
    rules_built: tuple[str, ...]


def is_spec_path(path: str) -> bool:
    """Whether ``path`` lies in the ``specification`` protected class.

    The candidate names these paths in its settings (GEN-E16): the inside
    document, ``spec/``, ``suite/`` and ``generations/``. A path outside them
    is not a change to the specification and is judged by DEL-R21 like any
    other change. The match is owned by
    :func:`dev_org.core.generation.switch.protected_paths.is_protected`, so the class's paths
    and patterns live in one place (GEN-R46).
    """
    return is_protected(path)


def _rule_id_and_status(line: str | None) -> tuple[str, str] | None:
    """The rule/example identifier and status of a status line, or None."""
    if line is None:
        return None
    match = RULE_OR_EXAMPLE_LINE.match(line)
    if match is None:
        return None
    return match.group(1), match.group(2)


def _line_change_kind(change: LineChange) -> str | None:
    """The permitted status shape of one changed line, or None when invalid.

    Returns a short word -- ``target_to_built``, ``today_removed``,
    ``marker_rewritten``, ``proof_added`` -- for each of GEN-R15's four
    permitted changes, and None for a line that changes the specification in
    any other way. The marker's own text is not judged here (a marker may
    only have its reason rewritten); only its shape is checked.
    """
    if change.is_replacement:
        return _replacement_kind(change.old, change.new)
    if change.is_removal:
        return _removal_kind(change.old)
    return _addition_kind(change.new)


def _replacement_kind(old: str | None, new: str | None) -> str | None:
    """A line that became another: target->built, a proof, or a marker's reason."""
    if old is None or new is None:
        return None
    if NOT_RUN_MARKER.match(old) and NOT_RUN_MARKER.match(new):
        return "marker_rewritten"
    return _status_turn_kind(_rule_id_and_status(old), _rule_id_and_status(new))


def _status_turn_kind(old: tuple[str, str] | None, new: tuple[str, str] | None) -> str | None:
    """A status line that became another: permitted only for the same rule, ending ``built``."""
    if old is None or new is None or old[0] != new[0]:
        return None
    return _STATUS_TURNS.get((old[1], new[1]))


def _removal_kind(old: str | None) -> str | None:
    """A removal alone: the ``Today:`` sentence a status ends."""
    if TODAY_LINE.match(old or ""):
        return "today_removed"
    return None


def _addition_kind(new: str | None) -> str | None:
    """An addition alone: a proof, a marker, or the ``built`` half of a rewrite.

    An added ``built`` status line is the added half of a target->built
    rewrite and is permitted only when the diff also removes its target
    line; that pairing is checked by :func:`decide`, so the line itself is
    not refused here.
    """
    if PROOF_LINE.match(new or ""):
        return "proof_added"
    if NOT_RUN_MARKER.match(new or ""):
        return "marker_rewritten"
    return None


def _added_built_rules(lines: Iterable[LineChange]) -> set[str]:
    """The rule/example ids a change adds with status ``built``.

    A replacement's new line is an addition too when the change really turns
    the rule built: the old line held ``target`` and the new holds ``built``.
    A line that already said ``built`` and only gains a ``Proof:`` is not a
    new built line; it names the proof and needs no matching removal.
    """
    added: set[str] = set()
    for change in lines:
        if change.new is None:
            continue
        new_id = _rule_id_and_status(change.new)
        if new_id is None or new_id[1] != "built":
            continue
        old_id = _rule_id_and_status(change.old)
        if old_id is not None and old_id[0] == new_id[0] and old_id[1] == "built":
            continue  # already built; only a proof was added
        added.add(new_id[0])
    return added


def _removed_target_rules(lines: Iterable[LineChange]) -> set[str]:
    """The rule/example ids a change removes with status ``target``.

    A replacement's old line is a removal too: a target->built rewrite
    removes the target line and adds the built line. A pure removal or the
    old side of a replacement both count.
    """
    removed: set[str] = set()
    for change in lines:
        old_id = _rule_id_and_status(change.old)
        if old_id is not None and old_id[1] == "target":
            removed.add(old_id[0])
    return removed


def _named_tests(lines: Iterable[LineChange]) -> tuple[str, ...]:
    """The ``tests/...`` nodes a change names, in the order they appear.

    A ``built`` rule names its proof somewhere in its own paragraph
    (vocabulary page), and GEN-R15 lets a status change add that proof. This
    reads every node named on an added line, so the caller can require each
    to exist on the branch and pass in its checks.
    """
    named: list[str] = []
    for change in lines:
        if change.new is None:
            continue
        for token in re.findall(r"([\w./<>-]*tests/[\w./<>-]+\.py::[\w.]+)", change.new):
            if token not in named:
                named.append(token)
    return tuple(named)


def map_id_to_status(lines: Iterable[LineChange]) -> Mapping[str, str]:
    """The rules/examples a change turns ``built``, as a name -> built map.

    Only ids whose ``target`` status line was removed and whose ``built``
    status line was added are mapped; an id the change touches on only one
    side is not mapped, so the caller can tell a real target->built rewrite
    from a stray half.
    """
    removed = _removed_target_rules(lines)
    added = _added_built_rules(lines)
    return dict.fromkeys(sorted(removed & added), "built")


def _line_concerns(changes: Iterable[LineChange]) -> list[str]:
    """One concern for each changed line that is none of GEN-R15's four shapes."""
    return [
        f"{change.path}: a change to the specification that is not one of "
        f"GEN-R15's four: {change.old or ''!r} -> {change.new or ''!r}"
        for change in changes
        if _line_change_kind(change) is None
    ]


def _pairing_concerns(removed: set[str], added: set[str]) -> list[str]:
    """One concern for each target->built rewrite that has only one of its two sides."""
    return [
        *(
            f"`{ident}` target was removed without its built line (`target` to nothing)"
            for ident in sorted(removed - added)
        ),
        *(f"`{ident}` built was added without removing its target line" for ident in sorted(added - removed)),
    ]


def _test_concerns(named: Iterable[str], on_branch: set[str], passing: set[str]) -> list[str]:
    """One concern for each named test that is not on the branch, or does not pass there."""
    concerns: list[str] = []
    for test in named:
        if test not in on_branch:
            concerns.append(f"`{test}` is not on the branch")
        elif test not in passing:
            concerns.append(f"`{test}` does not pass in the checks")
    return concerns


def decide(
    changes: list[LineChange],
    *,
    branch_tests: Iterable[str] = (),
    passing_tests: Iterable[str] = (),
) -> SliceMerge:
    """Decide whether a change to the specification may merge as ``status_only``.

    ``changes`` is every changed line of the pull request that lies in a
    ``specification`` path (only those count). ``branch_tests`` are the tests
    that exist on the branch, and ``passing_tests`` the ones that pass in its
    checks -- the caller reads both at the adapter edge. A change is
    ``status_only`` when every line is one of GEN-R15's four permitted
    shapes, the target->built rewrites are complete on both sides, and each
    test it names is on the branch and passing; otherwise it waits for the
    owner and is judged ``protected``.
    """
    spec_changes = [change for change in changes if is_spec_path(change.path)]
    removed = _removed_target_rules(spec_changes)
    added = _added_built_rules(spec_changes)
    concerns = [
        *_line_concerns(spec_changes),
        *_pairing_concerns(removed, added),
        *_test_concerns(_named_tests(spec_changes), set(branch_tests), set(passing_tests)),
    ]
    rules_built = tuple(sorted(removed & added))
    if concerns:
        return SliceMerge(
            kind=SliceMergeKind.PROTECTED,
            status_only=False,
            reason="the change to the specification is not status_only; it waits for the owner",
            concerns=tuple(dict.fromkeys(concerns)),
            rules_built=rules_built,
        )
    return SliceMerge(
        kind=SliceMergeKind.STATUS_ONLY,
        status_only=True,
        reason="checks green, complete; only statuses in the specification changed",
        concerns=(),
        rules_built=rules_built,
    )


__all__ = [
    "NOT_RUN_MARKER",
    "PROOF_LINE",
    "RULE_OR_EXAMPLE_LINE",
    "SPECIFICATION_PATHS",
    "STATUS_ONLY_RULE",
    "TODAY_LINE",
    "LineChange",
    "SliceMerge",
    "SliceMergeKind",
    "decide",
    "is_spec_path",
    "map_id_to_status",
]
