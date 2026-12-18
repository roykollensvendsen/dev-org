"""How a merge-conflicted own pull request is repaired (t-GH-868).

The repair is deterministic policy: :func:`classify_conflict` reads the
conflicted paths the gateway reports and picks one of three actions. The
gateway does the git and GitHub work behind ``ConflictResolutionGateway``;
the core knows only that contract (ADR-DEV-011/012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from dev_org.core.branches import GENERATED_FILES
from dev_org.core.merge.model import _as_sequence

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True)
class ConflictKind:
    """How the conflict under test is repaired, decided by :func:`classify_conflict`.

    ``action`` is one of the three behaviours of t-GH-868: ``regenerate`` when
    the conflict is only in files a script generates, ``close_removed`` when it
    touches code main removed or renamed (no hand resolution can save it), and
    ``pass_over`` when it reaches hand-written code -- which is out of scope and
    stays a fresh delivery. ``paths`` names the conflicted files behind the
    decision and ``reason`` is one plain sentence for the trace.
    """

    action: Literal["regenerate", "close_removed", "pass_over"]
    paths: tuple[str, ...] = ()
    reason: str = ""


def classify_conflict(
    *,
    conflicting: tuple[str, ...],
    generated: tuple[str, ...] = (),
    removed: tuple[str, ...] = (),
) -> ConflictKind:
    """Decide how a conflicted pull request is repaired from its conflicted paths.

    The repair is deterministic policy, not a model opinion (t-GH-868). A
    conflict that reaches hand-written code is never resolved by dev-org: it
    stays a fresh delivery (the ``pass_over`` off-scope rule). When nothing
    hand-written conflicts, a conflict touching code main removed or renamed is
    closed under a partial tag -- no resolution can save it -- and a conflict
    only in files a script generates is repaired by running the script again.
    ``conflicting`` is every path the rebase could not merge (the other three
    names are overlapping views of it), ``generated`` the subset that a script
    generates, ``removed`` the subset that main no longer carries.
    """
    handed = tuple(path for path in conflicting if path not in generated)
    if any(path not in removed for path in handed):
        return ConflictKind(
            "pass_over",
            paths=conflicting,
            reason="a conflict that reaches hand-written code stays a fresh delivery",
        )
    if removed:
        return ConflictKind(
            "close_removed",
            paths=removed,
            reason=(
                "a conflict touching code main removed cannot be resolved; "
                "the PR is closed and the work tagged"
            ),
        )
    if generated:
        return ConflictKind(
            "regenerate",
            paths=generated,
            reason="the conflict is only in files a script generates, which are regenerated from main",
        )
    return ConflictKind(
        "pass_over",
        paths=conflicting,
        reason="a conflict whose paths cannot be classified is passed over for a person",
    )


#: The conflict actions of t-GH-868 that the core may hand a capable gateway.
#: A ``regenerate`` action repairs the branch on origin; a ``close_removed``
#: action preserves the head and releases the issue. A gateway without these
#: leaves every conflicted PR for a person, exactly as the loop did before.
_CONFLICT_ACTIONS = frozenset({"regenerate", "close_removed"})


@runtime_checkable
class ConflictResolutionGateway(Protocol):
    """What resolving a merge-conflicted own PR needs from the gateway (t-GH-868).

    Separate from ``MergeGateway``: resolving a conflict is a different mandate
    from arming a merge. The gateway owns the git and GitHub work -- reading
    which paths conflict, running a regenerating script against a real checkout,
    tagging a preserved head and closing a PR. The core decides only the kind of
    repair (:func:`classify_conflict`) from the facts the gateway reports, so
    it knows the contract, never how the adapter works (ADR-DEV-011/012).
    """

    def pr_conflict(self, *, pr: str) -> Mapping[str, object] | None:
        """The conflicted paths of a dirty PR, or None when unreadable.

        The ``conflicting`` view is every path that could conflict, ``generated``
        the subset a script generates and ``removed`` the subset main no longer
        carries, so the core can decide the repair.
        """
        ...

    def regenerate_conflict_pr(
        self, *, pr: str, branch: str, paths: tuple[str, ...], commands: tuple[str, ...]
    ) -> tuple[str, ...]:
        """Take main's version of the generated paths, rerun their scripts, push.

        Returns the regenerated paths the trace can name.
        """
        ...

    def close_removed_code_pr(
        self, *, pr: str, branch: str, head_sha: str, issue: str, removed: tuple[str, ...]
    ) -> str:
        """Preserve the head under a partial tag, comment, close, and release.

        Returns the tag name.
        """
        ...


def _conflict_commands(paths: tuple[str, ...]) -> tuple[str, ...]:
    """The distinct regenerating command for each generated path, in order."""
    seen: list[str] = []
    for path in paths:
        command = GENERATED_FILES.get(path)
        if command and command not in seen:
            seen.append(command)
    return tuple(seen)


def _conflict_facts(facts: Mapping[str, object]) -> dict[str, tuple[str, ...]]:
    """Shape a gateway's conflict report into the classifier's three path views.

    The gateway reports the conflicted paths plus, where it can tell, the subset
    a script generates and the subset main removed or renamed. A view that is
    absent or unreadable reads empty, so the classifier judges only what the
    gateway knew (the ``conflicting`` view always carries every conflicted path).
    """
    return {
        name: tuple(str(path) for path in _as_sequence(facts.get(name)) if str(path))
        for name in ("conflicting", "generated", "removed")
    }
