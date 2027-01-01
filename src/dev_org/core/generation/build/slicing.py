"""Slicing: write a build's slices as issues on a new board, and keep the record.

Before a build, a session of the parent writes its slices as issues on the
new board (GEN-R47, OD-GEN-13). It reads only the new repository, as
builders do (GEN-R16). The owner then reads the slices, writes the budget in
the epic, and marks the first ones ready. The order on the board is the
order of the work: priorities and ``Depends on``, never a list in a file
(GEN-R4). The record says who wrote the slices and how many were rewritten
during the build. An edit by the operator to a slice's body after it was
marked ready is a step-in (GEN-R25).

This module is the *writer* of that surface and nothing else. It renders the
body of each slice in the template of GEN-E18, writes the slices as issues
through a board contract, and produces the write record -- who wrote them
and how many were rewritten. It reads no board until :func:`write_slices` is
called, and knows no adapter: the caller chooses the concrete board
(ADR-DEV-011, ADR-DEV-012). Each slice names, in its criteria, the rules and
examples it builds (GEN-R15), so the board and the record both carry what a
slice claims.

Two rewrites are told apart on the board (GEN-R47, GEN-R25):

- a *rewrite* is a change the build makes to a slice's body before it takes
  the slice up -- a slice written again, which the record counts;
- a *step-in* is an edit by the operator to a slice's body after it was
  marked ready -- the record names it and never counts it as a rewrite.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.model.names.labels import READY_LABEL, TYPE_DELIVERY_LABEL

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The milestone the owner sets for the build's slices (GEN-E16, GEN-E17).
BUILD_MILESTONE = "Iteration 1"

#: The reason line for a slice an operator edited after it was marked ready.
STEP_IN = "operator edited a ready slice"
#: The reason line for a slice the build rewrote before taking it up.
REWRITTEN = "rewritten before the build took it up"


@runtime_checkable
class SliceBoard(Protocol):
    """The new-board surface the slice writer needs, and nothing more.

    ``create_issue`` creates an issue with its labels and milestone;
    ``fetch_changes`` returns the open issues (in the common work model,
    each with ``external_id`` or ``number``, ``title``, ``body`` and
    ``labels``) so the writer can re-read what it wrote and tell a rewrite
    from an operator's step-in.
    """

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue; return its number."""
        ...

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return the open issues with their labels and bodies."""
        ...


@dataclass(frozen=True)
class BuildSlice:
    """One slice of the build, in the shape GEN-E18 writes.

    ``rules`` is the ordered set of identifiers (a surface letter and a
    number, like ``CLI-E12`` or ``GEN-R15``) the slice builds; its acceptance
    criteria name them so the build merges the slice only when they pass as
    tests (GEN-R15). ``expected_files`` are the files the slice may touch and
    ``depends_on`` the issues it must wait for -- the board's order, never a
    list in a file (GEN-R4).
    """

    title: str
    short_name: str
    why: str
    criteria: tuple[str, ...]
    expected_files: tuple[str, ...] = ()
    depends_on: tuple[int, ...] = ()
    out_of_scope: str | None = None
    rules: tuple[str, ...] = ()


@dataclass(frozen=True)
class SlicesWritten:
    """The write record of one run: who wrote the slices and what it wrote.

    ``by`` names the writer (a session of the parent, GEN-R47). ``created``
    maps each new slice's issue number to its title, in the order written --
    the record says who wrote the slices. ``bodies`` maps each issue number
    to its body exactly as rendered, so the build later compares the board
    against these bodies to count what was rewritten during the build.
    """

    by: str
    created: tuple[tuple[int, str], ...] = ()
    bodies: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class SliceRewrite:
    """One slice changed during the build: rewritten, or a step-in.

    ``issue`` is the slice's number on the board, ``title`` its title, and
    ``reason`` one of :data:`REWRITTEN` or :data:`STEP_IN` (GEN-R47,
    GEN-R25). The record counts rewrites and names step-ins; the two are
    never confused.
    """

    issue: int
    title: str
    reason: str


def render_slice_body(*, epic: int, slice_: BuildSlice) -> str:
    """One slice's body in the template shape of GEN-E18.

    The epic line, the short-name line, then ``## Why``, ``## Acceptance
    criteria`` (the criteria, which name the rules/examples the slice
    builds), ``## Out of scope`` when there is one, ``## Expected files`` and
    ``## Depends on``. The body reads back through
    :func:`dev_org.model.slices.slice_parser.parse_slice` with the criteria, files
    and dependencies intact (BOARD-R4).
    """
    lines: list[str] = []
    lines.append(f"Part of epic #{epic}")
    lines.append("")
    lines.append(f"Short name: {slice_.short_name}")
    lines.append("")
    lines.extend(["## Why", ""])
    lines.extend(slice_.why.splitlines())
    lines.extend(["", "## Acceptance criteria", ""])
    lines.extend(f"- [ ] {criterion}" for criterion in slice_.criteria)
    if slice_.out_of_scope:
        lines.extend(["", "## Out of scope", "", *slice_.out_of_scope.splitlines()])
    lines.extend(["", "## Expected files", ""])
    lines.extend(f"- {path}" for path in slice_.expected_files)
    lines.extend(["", "## Depends on", ""])
    if slice_.depends_on:
        lines.extend(f"- #{number}" for number in slice_.depends_on)
    else:
        lines.append("- nothing")
    return "\n".join(lines) + "\n"


def labels_for_build_slice(priority: int | None = None, *, ready: bool = False) -> tuple[str, ...]:
    """A build slice's labels: ``type:delivery``, the priority, and ``ready``.

    The owner marks the first slices ready (GEN-E17); a session that writes
    the slices before the build does not mark them ready itself, so ``ready``
    is off by default and a caller passes ``ready=True`` only when it carries
    out the owner's marking. The priority (an optional ``prio:N``) is the
    slice's place in the board's order (GEN-R4).
    """
    labels: list[str] = [TYPE_DELIVERY_LABEL]
    if priority is not None:
        labels.append(f"prio:{priority}")
    if ready:
        labels.append(READY_LABEL)
    return tuple(labels)


def write_slices(  # noqa: PLR0913 - the writer's own facts; keyword-only callers
    board: SliceBoard,
    *,
    slices: Iterable[BuildSlice],
    written_by: str,
    epic: int,
    milestone: str | None = BUILD_MILESTONE,
    priority: int | None = None,
    mark_ready: bool = False,
) -> SlicesWritten:
    """Write the build's slices as issues on the new board.

    Each slice is created with the body of GEN-E18 and the labels of
    :func:`labels_for_build_slice`. When ``mark_ready`` is false (the
    default; the owner marks the first slices ready by hand, GEN-E17) no
    slice carries ``ready``. The record names ``written_by`` and every
    created issue, so a later run knows which slices this session wrote and
    how many were rewritten during the build (GEN-R47).
    """
    labels = labels_for_build_slice(priority, ready=mark_ready)
    created: list[tuple[int, str]] = []
    bodies: list[tuple[int, str]] = []
    for slice_ in slices:
        body = render_slice_body(epic=epic, slice_=slice_)
        number = board.create_issue(
            title=slice_.title,
            body=body,
            labels=labels,
            milestone=milestone,
        )
        created.append((int(number), slice_.title))
        bodies.append((int(number), body))
    return SlicesWritten(written_by, tuple(created), tuple(bodies))


def changes_since_written(board: SliceBoard, written: SlicesWritten) -> tuple[SliceRewrite, ...]:
    """The slices rewritten during the build, and the step-ins (GEN-R47).

    Each recorded issue's body is compared with the board's current body; a
    difference is read from the record alone, so no caller needs to reproduce
    what the writer rendered. A changed slice that now carries ``ready`` was
    marked ready and then edited -- an operator's step-in (GEN-R25), reported
    with reason :data:`STEP_IN` and never counted as a rewrite; a changed
    slice not marked ready is a rewrite by the build (reason
    :data:`REWRITTEN`). An issue gone from the board is left out: the record
    counts rewrites of what the build is writing, and a deleted issue is a
    board event the build sees elsewhere.
    """
    recorded = {str(number): body for number, body in written.bodies}
    open_issues = {_issue_number(row): row for row in board.fetch_changes()}
    titles = {str(number): title for number, title in written.created}
    rewrites: list[SliceRewrite] = []
    for number, body in recorded.items():
        row = open_issues.get(number)
        if row is None:
            continue
        current = str(row.get("body") or "")
        if current == body:
            continue
        ready = READY_LABEL in {str(label) for label in _labels_of(row.get("labels"))}
        reason = STEP_IN if ready else REWRITTEN
        rewrites.append(SliceRewrite(int(number), titles.get(number, ""), reason))
    return tuple(rewrites)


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
    "REWRITTEN",
    "STEP_IN",
    "BuildSlice",
    "SliceBoard",
    "SliceRewrite",
    "SlicesWritten",
    "changes_since_written",
    "labels_for_build_slice",
    "render_slice_body",
    "write_slices",
]
