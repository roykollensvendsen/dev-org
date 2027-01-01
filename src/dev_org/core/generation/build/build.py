"""Build: the candidate repository of generation N+1 is built on a new board.

Generation N builds the candidate for generation N+1 in a new repository
that holds no code, created by the owner (GEN-R14, OD-GEN-1). It starts with
the files and settings of GEN-E16 -- the specification at the frozen
version, an empty status page, the records of earlier generations and one
check. While the build runs, the new repository is the hub's one project
(DEL-R9), and the build is an iteration of its own: it starts when the owner
marks its first slice ready and starts the loop (GEN-E17). An epic never
carries ``ready`` (BOARD-R32).

This module decides the build's frame and nothing else. It holds what a
build is -- which generation builds which candidate, in which repository --
and the two gates the build stands on: that a build starts only when the
owner has marked its first slice ready and marked nothing else first, and
that while the build runs the hub runs one project only (DEL-R9), so a
second project in the settings is refused. It reads a board through a small
contract and knows no adapter (ADR-DEV-011, ADR-DEV-012). How a slice is
merged -- only when its rules and examples pass as tests, and only as a
``status_only`` change -- is :mod:`dev_org.core.generation.build.slice_merge`; how the slices
are written is :mod:`dev_org.core.generation.build.slicing`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.generation.build.slicing import BUILD_MILESTONE
from dev_org.core.generation.switch.protected_paths import (
    KEPT_APART_ENFORCED,
    KEPT_APART_TOLD_ONLY,
)
from dev_org.model.names.labels import READY_LABEL, TYPE_DELIVERY_LABEL, TYPE_EPIC_LABEL
from dev_org.model.results.generation_lock import lock_refusal

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The owner named the repository `devorg` on 4 December 2026 (OD-GEN-1).
#: The placeholder form stays for a build that has not named its candidate.
IDENTITY = "devorg"


@runtime_checkable
class BuildBoard(Protocol):
    """The board surface a build's start decision needs, and nothing more.

    ``fetch_changes`` returns the open issues in the common work model (each
    with ``external_id`` or ``number``, ``labels``, and ``body``), so the
    decision can see the first slice the owner marked ready (GEN-E17).
    """

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return the open issues with their number, labels and body."""
        ...


@dataclass(frozen=True)
class GenRecord:
    """The record line every generation keeps about its own build.

    ``generation`` is the number the build is *for* (``n + 1``), ``parent``
    the generation that builds it (``n``), ``candidate`` the new repository's
    name (``devorg`` when OD-GEN-1's settled name applies), and ``kept_apart``
    how the parent keeps the candidate apart (GEN-R46): ``told_only``, or
    ``enforced`` once a container exists (GEN-R16). The two words are the
    canonical ones of :mod:`dev_org.core.generation.switch.protected_paths`; the record page
    shows ``told only, not enforced`` for the first.
    """

    generation: int
    parent: int
    candidate: str = IDENTITY
    repository: str | None = None
    kept_apart: str = KEPT_APART_TOLD_ONLY

    def __post_init__(self) -> None:
        """A build builds its own generation from the one before (GEN-R14)."""
        if self.generation <= self.parent:
            msg = (
                f"the candidate is generation {self.generation}, built from parent "
                f"{self.parent}; a build always builds a higher generation"
            )
            raise ValueError(msg)


@dataclass(frozen=True)
class BuildStart:
    """Whether the build has started this loop, and why.

    ``started`` is true only when the owner has marked the first slice ready
    (GEN-E17) and no project but the new repository is set (DEL-R9).
    ``reason`` names the one thing that still waits, in the voice of the
    loop's status line, so ``dev-org start`` prints exactly why nothing
    started.
    """

    started: bool
    reason: str


def first_slice_ready(issues: Iterable[dict[str, object]]) -> str | None:
    """The first ready slice of the build, or None when none is ready.

    GEN-E17 starts the build when one slice is ready. A slice is an issue
    labelled ``type:delivery`` and ``ready``; an epic (``type:epic``) never
    carries ``ready`` (BOARD-R32), so a ``ready`` epic is not a slice and is
    ignored. Returns the issue's number as a string, or None.
    """
    for row in issues:
        labels = {str(label) for label in _labels_of(row.get("labels"))}
        if TYPE_EPIC_LABEL in labels:
            continue
        if TYPE_DELIVERY_LABEL in labels and READY_LABEL in labels:
            return _issue_number(row)
    return None


def hub_projects(configured_projects: Iterable[str] | None = None) -> tuple[bool, str]:
    """The hub's project state while a build runs: ``(ok, project_or_reason)``.

    DEL-R9 refuses a second project in the settings: while the build runs,
    the new repository is the hub's one project and anything else is refused.
    Returns ``True`` and the name of that one project when there is exactly
    one; otherwise ``False`` and the sentence naming what is wrong -- a hub
    with no project cannot build, and a second project alongside the
    candidate breaks the rule.
    """
    projects = list(configured_projects or ())
    if len(projects) == 0:
        return False, "the hub has no project; the build's new repository is the one project"
    if len(projects) == 1:
        return True, projects[0]
    return False, f"the hub has {len(projects)} projects; DEL-R9 allows only the build's new repository"


def build_start(
    board: BuildBoard,
    *,
    configured_projects: Iterable[str] | None = None,
    generation: int | None = None,
    settings: Mapping[str, str] | None = None,
) -> BuildStart:
    """Decide whether the build starts this loop, and why not when it does not.

    Two gates stand before the build (GEN-E17, DEL-R9): the owner has marked
    the first slice ready, and the hub runs the build's new repository as its
    only project. When the first slice is ready and the hub has that one
    project, the build starts; otherwise the returned reason names the one
    thing that waits, so ``dev-org start`` prints it and starts nothing.

    A third gate comes first (GEN-R46): when the caller names the candidate's
    ``generation`` and its ``settings``, a generation from 2 on whose settings
    grant the class ``specification`` is refused, naming the switch.
    """
    if generation is not None:
        refusal = lock_refusal(generation, settings)
        if refusal is not None:
            return BuildStart(started=False, reason=refusal)
    issues = board.fetch_changes()
    ready = first_slice_ready(issues)
    if ready is None:
        return BuildStart(started=False, reason="the owner has not marked the first slice ready yet")
    ok, project = hub_projects(configured_projects=configured_projects)
    if not ok:
        return BuildStart(started=False, reason=project)
    return BuildStart(
        started=True,
        reason=f"the build of {project} starts from its first ready slice #{ready}",
    )


def _issue_number(row: dict[str, object]) -> str:
    """An issue's number from the common work model (``external_id`` first)."""
    value = row.get("external_id", row.get("number", ""))
    return str(value)


def _labels_of(value: object) -> list[str]:
    """Issue labels from the common work model: names or strings."""
    if not isinstance(value, list):
        return []
    labels: list[str] = []
    for item in value:
        if isinstance(item, dict):
            name = item.get("name")
            if isinstance(name, str):
                labels.append(name)
        elif isinstance(item, str):
            labels.append(item)
    return labels


__all__ = [
    "BUILD_MILESTONE",
    "IDENTITY",
    "KEPT_APART_ENFORCED",
    "KEPT_APART_TOLD_ONLY",
    "BuildBoard",
    "BuildStart",
    "GenRecord",
    "build_start",
    "first_slice_ready",
    "hub_projects",
]
