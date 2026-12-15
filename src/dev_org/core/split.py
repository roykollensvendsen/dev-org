"""Split: propose, validate, and carry out breaking one issue into slices.

An umbrella issue covering a whole surface is too big for one delivery
(BOARD-R5 allows two or three criteria, and one issue is one pull
request). The session that faces such an issue -- or a surface page whose
``target`` rules outnumber one slice -- builds a split proposal (BOARD-R29,
BOARD-E16): every criterion of the issue stands in exactly one part, word
for word, each part keeps two or three criteria, a part that builds on the
issue depends on it, and no parts depend in a circle. Reading a surface
page is :mod:`dev_org.core.spec_surface`; reading an issue body is
:mod:`dev_org.core.slice_parser`.

``dev-org approve <issue>`` then carries the newest proposal out exactly
once (BOARD-R30, BOARD-R31): each new slice is created with the template
body and the old issue's epic line, priority, milestone and ``area:``
labels plus ``type:delivery`` and ``ready``; the old issue's criteria are
rewritten with a line naming what moved; the ``answered`` comment is
written; and ``needs:split`` comes off the issue and its pull request. For
an umbrella no part keeps (the operator marked ``needs:split`` by hand)
``ready`` also comes off, so the loop never picks the whole issue
(BOARD-R14), and a ``## Split into`` list names the slices. A split never
runs while a delivery of the issue is in flight, and a run that stops in
the middle goes on where it stopped: a part already created is found by
its hidden ``<!-- devorg:split-slice <issue> part <n> -->`` line and is
not created twice. Attempt counting and the report a run is judged by stay
the delivery surface's (DEL-R14, BOARD-R26): carrying out a split starts
no attempt and changes no count. The delivery surface also owns the
time-out event and the draft pull request it opens (DEL-R12); this
module's reaction to a time-out is :func:`post_timeout_split_note`, which
validates the engine's answer, writes the split note of BOARD-E8 through
the comment writer, and adds ``needs:split`` to the issue in the same
step -- after which the selector starts no further attempt until
``dev-org approve`` carries the proposal out.

The proposal travels as the JSON object of BOARD-E16 inside the newest
``<!-- devorg:split -->`` comment on the issue, which is where
``dev-org show`` reads its ``proposed`` field from. This module knows only
the :class:`SplitBoard` contract; choosing the concrete board adapter is
the caller's job (ADR-DEV-012).

Before any attempt, BOARD-R49 has dev-org write that proposal itself, and
BOARD-R52 has it decide that an issue is too large. :func:`propose_a_split`
writes the one ``split`` note from the engine session's proposal (a callable
the caller wires; a stand-in in a test), and :func:`flag_split_needs`
marks an open delivery too large for one slice -- over a count of BOARD-R5
-- with ``needs:split`` once, so the selector starts no delivery of it and
dev-org never asks the same question again. See ADR-DEV-029.

One count of BOARD-R5 is no reason for a split: a title over 60 characters
asks for shortening, not dividing (t-GH-824). When the title alone breaks
the size check, :func:`flag_split_needs` asks an engine seam
(``shorten_title``, a callable the caller wires) for a shorter title,
writes it, and keeps the old one in a comment -- the undo -- without ever
setting ``needs:split``. An engine that cannot shorten (None, too long,
unchanged) leaves the issue flagged as before, with the reason. See
ADR-DEV-031.

Size by count is not the only evidence that an issue is too big: a delivery
that ends as an unfinished draft again and again shows it (t-GH-909).
:func:`flag_split_on_evidence` acts on that evidence itself -- an issue
whose delivery history (``endings`` the caller reads from dev-org's trace)
ended unfinished :data:`UNFINISHED_IN_A_ROW` times in a row is marked
``needs:split``, has the ready label taken off, and is asked for a split
before a third attempt is spent. The note names the evidence it acted on,
and flags any criterion the last draft showed only the owner can carry out
(a second machine, the owner's hands) as an owner-run part of its own.
"""

from __future__ import annotations

import functools
import json
import re
import textwrap
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from dev_org.core.comments import MAX_LINE_LENGTH, SPLIT, CommentBoard, PostResult, post_split_note
from dev_org.core.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.core.slice_parser import (
    Criterion,
    criteria_numbers_text,
    parse_slice,
    rewrite_after_split,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from datetime import datetime

    from dev_org.core.board import BoardIssue
    from dev_org.core.spec_surface import SpecSurface
    from dev_org.core.verdicts import CriterionVerdict

# The labels a split takes off (BOARD-R12, BOARD-R30) stand in
# dev_org.core.labels and are imported above; the names stay importable
# from here as before.

#: A part keeps two or three criteria (BOARD-R5).
MIN_CRITERIA = 2
MAX_CRITERIA = 3

#: The other counts of BOARD-R5 a new slice keeps.
MAX_TITLE_CHARS = 60
MAX_EXPECTED_FILES = 8

#: The hidden last lines that mark a proposal and its carry-out (BOARD-R23).
SPLIT_MARKER = "<!-- devorg:split -->"
ANSWERED_MARKER = "<!-- devorg:answered -->"

#: The hidden last line of the comment that keeps an old title (t-GH-824).
RENAMED_MARKER = "<!-- devorg:renamed -->"

_SPLIT_SLICE = re.compile(r"<!-- devorg:split-slice (\d+) part (\d+) -->")
_JSON_FENCE = re.compile(r"```json\n(.*?)```", re.DOTALL)


class SplitError(RuntimeError):
    """A split proposal cannot be carried out; the message says why."""


@runtime_checkable
class SplitBoard(Protocol):
    """The board surface a carried-out split needs, and nothing more."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue with title, body, labels, and milestone."""
        ...

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return open issues with their bodies, for the marker search."""
        ...

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the issue's comment bodies in the order they were written."""
        ...

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue with its labels and milestone; return its number."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update the owned fields of one issue (here: its body)."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        """The open delivery PR of an issue, or None: number, draft, labels."""
        ...

    def set_issue_labels(self, external_id: str, labels: tuple[str, ...]) -> None:
        """Replace an issue's (or a PR's) labels with the given set."""
        ...

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft pull request out of draft (a ``finish`` proposal)."""
        ...


@dataclass(frozen=True)
class SplitPart:
    """One part of a proposal: the criteria it takes and what it builds on."""

    part: int
    criteria: tuple[int, ...]
    issue: int | None = None
    title: str | None = None
    depends_on: tuple[int, ...] = ()
    depends_on_parts: tuple[int, ...] = ()
    expected_files: tuple[str, ...] = ()
    keeps_pr: int | None = None
    short_name: str | None = None
    why: str | None = None
    rules: tuple[str, ...] = ()


@dataclass(frozen=True)
class SplitProposal:
    """A split proposal as BOARD-E16 carries it: kind, parts, and context."""

    kind: str
    parts: tuple[SplitPart, ...] = ()
    surface: str | None = None
    target_rules: tuple[str, ...] = ()
    attempt: int | None = None
    pr: int | None = None
    asked_at: str | None = None


@dataclass(frozen=True)
class PartGroup:
    """One group a session makes when building a proposal from a surface.

    The grouping itself is the session's judgement -- which target rules
    belong together, and which part is the thinnest whole that works end
    to end (BOARD-R27) comes first -- while :func:`build_surface_proposal`
    checks the arithmetic: three to six parts, two or three criteria each,
    every criterion and every target rule in exactly one part.
    """

    criteria: tuple[int, ...]
    title: str | None = None
    rules: tuple[str, ...] = ()
    depends_on: tuple[int, ...] = ()
    depends_on_parts: tuple[int, ...] = ()
    expected_files: tuple[str, ...] = ()
    keep_issue: bool = False
    short_name: str | None = None
    why: str | None = None


@dataclass(frozen=True)
class ApproveResult:
    """What one ``approve`` run did, for the command to print."""

    status: str
    issue: int
    created: tuple[tuple[int, int], ...] = ()
    planned_parts: tuple[int, ...] = ()
    kept_part: int | None = None
    umbrella: bool = False
    pr: int | None = None


def split_slice_marker(issue: int, part: int) -> str:
    """The hidden line tying a created slice to its part (BOARD-R31)."""
    return f"<!-- devorg:split-slice {issue} part {part} -->"


# -- the proposal object (BOARD-E16) --------------------------------------


def _ints(value: object) -> tuple[int, ...]:
    """A tuple of ints from a JSON list; anything else reads as empty."""
    if not isinstance(value, list):
        return ()
    return tuple(int(item) for item in value if isinstance(item, int))


def _strs(value: object) -> tuple[str, ...]:
    """A tuple of strings from a JSON list; anything else reads as empty."""
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value if isinstance(item, str))


def _opt_int(value: object) -> int | None:
    """An int from a JSON value, or None when it is not one."""
    return value if isinstance(value, int) else None


def proposal_from_dict(data: Mapping[str, object]) -> SplitProposal:
    """Read one BOARD-E16 proposal object; malformed input is a SplitError."""
    try:
        raw_parts = data.get("parts")
        parts = tuple(
            SplitPart(
                part=int(item["part"]),
                criteria=_ints(item.get("criteria")),
                issue=_opt_int(item.get("issue")),
                title=str(item["title"]) if isinstance(item.get("title"), str) else None,
                depends_on=_ints(item.get("depends_on")),
                depends_on_parts=_ints(item.get("depends_on_parts")),
                expected_files=_strs(item.get("expected_files")),
                keeps_pr=_opt_int(item.get("keeps_pr")),
                short_name=str(item["short_name"]) if isinstance(item.get("short_name"), str) else None,
                why=str(item["why"]) if isinstance(item.get("why"), str) else None,
                rules=_strs(item.get("rules")),
            )
            for item in (raw_parts if isinstance(raw_parts, list) else [])
            if isinstance(item, dict)
        )
        return SplitProposal(
            kind=str(data.get("kind") or ""),
            parts=parts,
            surface=str(data["surface"]) if isinstance(data.get("surface"), str) else None,
            target_rules=_strs(data.get("target_rules")),
            attempt=_opt_int(data.get("attempt")),
            pr=_opt_int(data.get("pr")),
            asked_at=str(data["asked_at"]) if isinstance(data.get("asked_at"), str) else None,
        )
    except (KeyError, TypeError, ValueError) as error:
        msg = f"the split proposal is malformed: {error}"
        raise SplitError(msg) from error


def proposal_to_dict(proposal: SplitProposal) -> dict[str, object]:  # noqa: C901, PLR0912 - the BOARD-E16 writer's optional fields; kept as one for review
    """The BOARD-E16 object for a proposal, ready to embed in a comment."""
    parts: list[dict[str, object]] = []
    for part in proposal.parts:
        entry: dict[str, object] = {
            "part": part.part,
            "issue": part.issue,
            "criteria": list(part.criteria),
            "depends_on": list(part.depends_on),
        }
        if part.title is not None:
            entry["title"] = part.title
        if part.depends_on_parts:
            entry["depends_on_parts"] = list(part.depends_on_parts)
        if part.expected_files:
            entry["expected_files"] = list(part.expected_files)
        if part.keeps_pr is not None:
            entry["keeps_pr"] = part.keeps_pr
        if part.short_name is not None:
            entry["short_name"] = part.short_name
        if part.why is not None:
            entry["why"] = part.why
        if part.rules:
            entry["rules"] = list(part.rules)
        parts.append(entry)
    result: dict[str, object] = {"kind": proposal.kind, "parts": parts}
    if proposal.surface is not None:
        result["surface"] = proposal.surface
    if proposal.target_rules:
        result["target_rules"] = list(proposal.target_rules)
    if proposal.attempt is not None:
        result["attempt"] = proposal.attempt
    if proposal.pr is not None:
        result["pr"] = proposal.pr
    if proposal.asked_at is not None:
        result["asked_at"] = proposal.asked_at
    return result


def parse_proposal_comment(comment: str) -> SplitProposal | None:
    """The proposal a split comment carries, or None when it carries none.

    A comment is a split proposal when it ends with the hidden
    ``<!-- devorg:split -->`` line and holds the BOARD-E16 object in a
    ``json`` fence. A split note that says ``No split is proposed.``
    carries no proposal by design and reads as None here (and as the
    newest word in :func:`newest_proposal`). Any other marked comment
    without that block is malformed, not absent: the newest proposal
    must be readable before anything runs.
    """
    if SPLIT_MARKER not in comment:
        return None
    match = _JSON_FENCE.search(comment)
    if match is None:
        if "No split is proposed." in comment:
            return None
        msg = "the newest split proposal carries no machine-readable proposal block"
        raise SplitError(msg)
    try:
        data = json.loads(match.group(1))
    except ValueError as error:
        msg = f"the split proposal block is not valid JSON: {error}"
        raise SplitError(msg) from error
    if not isinstance(data, dict):
        msg = "the split proposal block is not a JSON object"
        raise SplitError(msg)
    return proposal_from_dict(data)


def newest_proposal(comments: Sequence[str]) -> tuple[SplitProposal, int] | None:
    """The newest split proposal and its comment's index, or None.

    The newest split note decides: when it proposes nothing, an older
    proposal standing above it is superseded, so the answer is None
    rather than the older proposal.
    """
    for index in range(len(comments) - 1, -1, -1):
        proposal = parse_proposal_comment(comments[index])
        if SPLIT_MARKER in comments[index]:
            return (proposal, index) if proposal is not None else None
    return None


def render_proposal_comment(proposal: SplitProposal, *, first_paragraph: str) -> str:
    """A split comment carrying a proposal: words for the operator, then JSON."""
    block = json.dumps(proposal_to_dict(proposal), indent=2, ensure_ascii=False)
    return f"{first_paragraph}\n\n```json\n{block}\n```\n\n{SPLIT_MARKER}\n"


# -- validation and building ----------------------------------------------


def _coverage_errors(numbers: Iterable[Any], universe: Iterable[Any], *, what: str) -> list[str]:
    """Every universe number in no part or in two, named one by one."""
    placed = list(numbers)
    errors: list[str] = []
    for number in sorted(set(universe)):
        count = placed.count(number)
        if count == 0:
            errors.append(f"{what} {number} is in no part")
        elif count > 1:
            errors.append(f"{what} {number} is in two parts")
    return errors


def _has_cycle(parts: Sequence[SplitPart]) -> bool:
    """Whether following depends_on_parts leads back to its own part."""
    graph = {part.part: part.depends_on_parts for part in parts}
    visiting: set[int] = set()
    visited: set[int] = set()

    def visit(node: int) -> bool:
        if node in visited:
            return False
        if node in visiting:
            return True
        visiting.add(node)
        found = any(visit(neighbour) for neighbour in graph.get(node, ()))
        visiting.discard(node)
        visited.add(node)
        return found

    return any(visit(part.part) for part in parts)


def validate_proposal(  # noqa: C901, PLR0912, PLR0913 - walks every part and field against BOARD-R29; one reader for review
    proposal: SplitProposal,
    *,
    issue: int,
    total_criteria: int,
    target_rules: Sequence[str] = (),
    min_parts: int = 2,
    max_parts: int = 6,
) -> None:
    """Check a proposal against BOARD-R29; raise SplitError naming every fault.

    Every criterion of the issue (numbered as the slice parser numbers
    them) stands in exactly one part; when ``target_rules`` are given,
    every one of them stands in exactly one part too and no other rule is
    claimed. Each part keeps the counts of BOARD-R5: two or three
    criteria, a title of at most 60 characters, and at most eight
    expected files. A part that builds on
    the issue depends on it, no part depends on itself, and no parts depend
    in a circle. The first part builds on no other part: it is the thinnest
    whole that works end to end (BOARD-R27), in the order the session
    numbered them.
    """
    errors: list[str] = []
    if proposal.kind not in {"split", "finish"}:
        errors.append(f"the proposal kind {proposal.kind!r} is neither split nor finish")
    if proposal.kind == "finish" and any(part.issue is None for part in proposal.parts):
        errors.append("a finish proposal creates no new slice, so every part keeps the issue")
    if proposal.kind == "split":
        if not min_parts <= len(proposal.parts) <= max_parts:
            errors.append(
                f"the proposal has {len(proposal.parts)} parts, not between {min_parts} and {max_parts}"
            )
        numbers = [part.part for part in proposal.parts]
        if sorted(numbers) != list(range(1, len(numbers) + 1)):
            errors.append("the part numbers are not 1..N in order")
        kept_part_no = next((p.part for p in proposal.parts if p.issue == issue), None)
        for part in proposal.parts:
            if not MIN_CRITERIA <= len(part.criteria) <= MAX_CRITERIA:
                errors.append(f"part {part.part} keeps {len(part.criteria)} criteria, not 2 or 3")
            if part.issue is not None and part.issue != issue:
                errors.append(f"part {part.part} names issue #{part.issue}, not #{issue} or a new slice")
            if part.issue is None and not (part.title or "").strip():
                errors.append(f"part {part.part} is a new slice with no title")
            if part.title is not None and len(part.title) > MAX_TITLE_CHARS:
                errors.append(f"part {part.part} has a title over 60 characters ({len(part.title)})")
            if len(part.expected_files) > MAX_EXPECTED_FILES:
                errors.append(f"part {part.part} lists {len(part.expected_files)} expected files, at most 8")
            if (
                kept_part_no is not None
                and part.part != kept_part_no
                and kept_part_no in part.depends_on_parts
                and issue not in part.depends_on
            ):
                # Building on the part that keeps the issue means building
                # on the issue itself: the slice must say so, or the
                # dependency is lost when the part numbers are resolved
                # to issue numbers at carry-out (BOARD-R29).
                errors.append(f"part {part.part} builds on #{issue} but does not depend on it")
            if part.issue == issue and issue in part.depends_on:
                errors.append(f"part {part.part} keeps #{issue} and also depends on it")
            for dependency in part.depends_on_parts:
                if dependency == part.part:
                    errors.append(f"part {part.part} depends on itself")
                elif dependency not in numbers:
                    errors.append(f"part {part.part} depends on part {dependency}, which is not there")
        if 1 in numbers:
            first = next(part for part in proposal.parts if part.part == 1)
            if first.depends_on_parts:
                errors.append("part 1 builds on another part; the first part is the thinnest whole")
        if sum(1 for part in proposal.parts if part.issue == issue) > 1:
            errors.append(f"more than one part keeps #{issue}")
        if _has_cycle(proposal.parts):
            errors.append("the parts depend on each other in a circle")
        errors.extend(
            _coverage_errors(
                (n for part in proposal.parts for n in part.criteria),
                range(1, total_criteria + 1),
                what="criterion",
            )
        )
        rules = [rule for part in proposal.parts for rule in part.rules]
        errors.extend(_coverage_errors(rules, target_rules, what="rule") if target_rules else [])
        errors.extend(
            f"rule {rule} is not a target rule of the surface"
            for rule in sorted(set(rules) - set(target_rules))
        )
    if errors:
        msg = "the split proposal does not cover the issue: " + "; ".join(errors)
        raise SplitError(msg)


def build_surface_proposal(  # noqa: PLR0913 - the surface-grouping inputs; keyword-only callers
    *,
    issue: int,
    criteria_texts: Sequence[str],
    surface: SpecSurface,
    groups: Sequence[PartGroup],
    min_parts: int = 3,
    max_parts: int = 6,
) -> SplitProposal:
    """Build a validated proposal from a session's grouping of a surface.

    ``groups`` is the session's judgement made explicit: the target rules
    of ``surface`` grouped into parts, first the thinnest whole that works
    end to end (BOARD-R27), each part naming the criteria numbers it takes
    (the criteria themselves stay the issue's words, checked here by
    number against ``criteria_texts``). Three to six parts by default --
    the shape of the hand-made run this replaces -- each keeping two or
    three criteria, with every criterion and every target rule in exactly
    one part. A group that keeps the issue (``keep_issue``) proposes the
    timeout shape of BOARD-E8; otherwise every part is a new slice and the
    issue is the umbrella they split from.
    """
    parts = tuple(
        SplitPart(
            part=index,
            criteria=group.criteria,
            issue=issue if group.keep_issue else None,
            title=None if group.keep_issue else group.title,
            depends_on=group.depends_on,
            depends_on_parts=group.depends_on_parts,
            expected_files=group.expected_files,
            short_name=group.short_name,
            why=group.why,
            rules=group.rules,
        )
        for index, group in enumerate(groups, start=1)
    )
    proposal = SplitProposal(
        kind="split",
        parts=parts,
        surface=surface.name,
        target_rules=surface.target_ids(),
    )
    validate_proposal(
        proposal,
        issue=issue,
        total_criteria=len(criteria_texts),
        target_rules=surface.target_ids(),
        min_parts=min_parts,
        max_parts=max_parts,
    )
    return proposal


def labels_for_new_slice(old_labels: Iterable[str]) -> tuple[str, ...]:
    """A new slice's labels: the old priority and areas, plus delivery, ready."""
    copied = [label for label in old_labels if label.startswith(("prio:", "area:"))]
    labels = [*copied, "type:delivery", READY_LABEL]
    return tuple(dict.fromkeys(labels))


# -- rendering the slice bodies and comments ------------------------------


def _day(when: datetime) -> str:
    """A date as the board writes one: ``2 Dec``, never with a leading zero."""
    return f"{when.day} {when.strftime('%b')}"


def _when(when: datetime) -> str:
    """An absolute moment as BOARD-R7 writes one: ``2 Dec at 09:31 CET``."""
    zone = when.tzname() or "UTC"
    return f"{_day(when)} at {when.strftime('%H:%M')} {zone}"


def render_slice_body(  # noqa: PLR0913 - the slice body's fields; keyword-only callers
    *,
    issue: int,
    total_criteria: int,
    epic: int | None,
    part: SplitPart,
    criteria_texts: Mapping[int, str],
    depends_on: tuple[tuple[int, str | None], ...],
    expected_files: tuple[str, ...],
    when: datetime,
) -> str:
    """One new slice's body in the template shape of BOARD-E9.

    The criteria stand word for word; ``## Why`` says from which issue and
    when it was split, with the operator's approval, and the session's own
    words for this part when it gave any. The hidden marker is the last
    line, which a second run looks for before creating the part again.
    """
    lines: list[str] = []
    if epic is not None:
        lines.append(f"Part of epic #{epic}")
        lines.append("")
    if part.short_name:
        lines.append(f"Short name: {part.short_name}")
        lines.append("")
    lines.extend(["## Why", ""])
    lines.append(f"Split from #{issue} on {_day(when)}, with the operator's approval.")
    if part.why:
        lines.extend(part.why.splitlines())
    else:
        noun = "criterion" if len(part.criteria) == 1 else "criteria"
        lines.append(
            f"This slice takes {len(part.criteria)} of #{issue}'s {total_criteria} "
            f"acceptance {noun}, word for word."
        )
    lines.extend(["", "## Acceptance criteria", ""])
    lines.extend(f"- [ ] {criteria_texts[number]}" for number in part.criteria)
    lines.extend(["", "## Expected files", ""])
    lines.extend(f"- {path}" for path in expected_files)
    lines.extend(["", "## Depends on", ""])
    if depends_on:
        lines.extend(
            f"- #{number} {title}".rstrip() if title else f"- #{number}" for number, title in depends_on
        )
    else:
        lines.append("- nothing")
    lines.extend(["", split_slice_marker(issue, part.part)])
    return "\n".join(lines) + "\n"


def render_answered_comment(  # noqa: PLR0913 - the answered-comment fields; keyword-only callers
    *,
    issue: int,
    proposal: SplitProposal,
    created: Mapping[int, int],
    kept_part: int | None,
    pr: int | None,
    when: datetime,
) -> str:
    """The ``answered`` comment a carried-out split writes (BOARD-E10)."""
    if proposal.kind == "finish":
        lead = f"**Answered.** The operator approved finishing #{issue} on {_when(when)}."
        sentences = [lead]
    else:
        lead = f"**Answered.** The operator approved the split of #{issue} on {_when(when)}."
        clauses: list[str] = []
        for part in proposal.parts:
            numbers = criteria_numbers_text(part.criteria)
            if part.part == kept_part:
                clauses.append(f"#{issue} keeps criteria {numbers}")
            else:
                clauses.append(f"the new #{created[part.part]} takes criteria {numbers}")
        sentences = [
            lead,
            ", ".join(clauses[:-1]) + (", and " if len(clauses) > 1 else "") + clauses[-1] + "."
            if clauses
            else lead,
        ]
    lines = [*sentences, ""]
    if kept_part is not None:
        keeps_pr = next((part.keeps_pr for part in proposal.parts if part.part == kept_part), None)
        shown_pr = keeps_pr if keeps_pr is not None else (pr if proposal.kind == "split" else None)
        if shown_pr is not None:
            lines.append(
                f"The next attempt on #{issue} goes on from the branch of draft pull request #{shown_pr}."
            )
    for part in proposal.parts:
        if part.part == kept_part or part.part not in created:
            continue
        waited_on = [created[dep] for dep in part.depends_on_parts if dep in created]
        waited_on.extend(number for number in part.depends_on)
        lines.extend(
            f"#{created[part.part]} depends on #{number}, so it waits until #{number} is merged."
            for number in waited_on
        )
    if lines[-1] != "":
        lines.append("")
    lines.append(ANSWERED_MARKER)
    return "\n".join(lines) + "\n"


# -- the time-out reaction: the split note of BOARD-E8 ---------------------


def _wrap_lines(text: str, *, initial: str = "", subsequent: str = "") -> list[str]:
    """One paragraph or list item as BOARD-R7 lays it out, at the widest line."""
    wrapped = textwrap.wrap(
        " ".join(text.split()),
        width=MAX_LINE_LENGTH,
        initial_indent=initial,
        subsequent_indent=subsequent,
        break_long_words=False,
        break_on_hyphens=False,
    )
    return wrapped or [initial.rstrip()]


def _word_number(number: int) -> str:
    """A small count as words, as BOARD-E8 writes it (``four``); digits beyond."""
    words = {
        0: "no",
        1: "one",
        2: "two",
        3: "three",
        4: "four",
        5: "five",
        6: "six",
        7: "seven",
        8: "eight",
        9: "nine",
        10: "ten",
        11: "eleven",
        12: "twelve",
    }
    return words.get(number, str(number))


def _with_full_stop(text: str) -> str:
    """One sentence as given, with its ending punctuation made sure of."""
    cleaned = " ".join(text.split())
    return cleaned if cleaned.endswith((".", "!", "?")) else f"{cleaned}."


def _verdict_lines(verdicts: Sequence[CriterionVerdict]) -> list[str]:
    """Where each criterion stands: its words, and the line under them."""
    lines = [f"Where the {_word_number(len(verdicts))} criteria stand:", ""]
    for verdict in verdicts:
        prefix = f"{verdict.n}. "
        lines.extend(_wrap_lines(verdict.text, initial=prefix, subsequent=" " * len(prefix)))
        lines.extend(_wrap_lines(verdict.evidence, initial=" " * len(prefix), subsequent=" " * len(prefix)))
    return lines


def _part_lines(part: SplitPart, *, issue: int, pr: int | None, priority: int | None) -> list[str]:
    """One proposed part as BOARD-E8 lists it: kept issue, or a new slice."""
    numbers = criteria_numbers_text(part.criteria)
    if part.issue == issue:
        lines = _wrap_lines(f"#{issue} keeps criteria {numbers}.", initial="- ", subsequent="  ")
        shown_pr = part.keeps_pr if part.keeps_pr is not None else pr
        if shown_pr is not None:
            lines.extend(
                _wrap_lines(
                    f"Its next attempt goes on from the branch of pull request #{shown_pr}.",
                    initial="  ",
                    subsequent="  ",
                )
            )
        return lines
    depends: list[str] = [f"#{number}" for number in part.depends_on]
    depends.extend(f"part {number}" for number in part.depends_on_parts)
    depends_text = ""
    if depends:
        joined = depends[0] if len(depends) == 1 else ", ".join(depends[:-1]) + f" and {depends[-1]}"
        depends_text = f", and depends on {joined}"
    priority_text = f", with priority {priority}" if priority is not None else ""
    lines = _wrap_lines(
        f"- A new slice takes criteria {numbers}{priority_text}{depends_text}:", subsequent="  "
    )
    if part.title:
        lines.extend(_wrap_lines(f'"{part.title}"', initial="  ", subsequent="  "))
    if part.expected_files:
        files = ", ".join(f"`{path}`" for path in part.expected_files)
        lines.extend(_wrap_lines(f"Expected files: {files}.", initial="  ", subsequent="  "))
    return lines


def _proposal_lines(
    proposal: SplitProposal | None, *, issue: int, pr: int | None, priority: int | None
) -> list[str]:
    """The proposal section: parts listed, a finish proposed, or none proposed."""
    if proposal is None:
        return _wrap_lines(f"No split is proposed. Split #{issue} by hand, then take off `needs:split`.")
    if proposal.kind == "finish":
        return _wrap_lines(
            f"Every criterion is checked, so dev-org proposes to finish #{issue} instead of splitting it."
        )
    lines = [f"Proposed split, into {_word_number(len(proposal.parts))} slices:", ""]
    for part in proposal.parts:
        lines.extend(_part_lines(part, issue=issue, pr=pr, priority=priority))
    return lines


def render_timeout_split_note(  # noqa: PLR0913 - the note's own facts; keyword-only callers
    *,
    issue: int,
    verdicts: Sequence[CriterionVerdict],
    proposal: SplitProposal | None = None,
    pr: int | None = None,
    priority: int | None = None,
    attempt: int | None = None,
    when: datetime | None = None,
    checks_note: str | None = None,
) -> str:
    """The ``split`` note of BOARD-E8 for a delivery that ran out of time.

    The first paragraph says how far the attempt came, in the engine's
    claimed count when nothing was checked. Then one verdict stands
    under each criterion's own words, the proposal is listed part by
    part (the issue keeping its own criteria, each new slice with the
    issue's priority, what it depends on, its title and its files), and
    the exact way to say yes closes it. With no proposal the note says
    ``No split is proposed.`` and asks for a split by hand (BOARD-R29);
    a ``finish`` proposal says every criterion is checked instead. The
    BOARD-E16 object rides in a ``json`` fence before the hidden line,
    which is how ``dev-org approve`` reads the newest proposal back.
    """
    total = len(verdicts)
    checked = sum(1 for verdict in verdicts if verdict.kind == "checked")
    claimed = sum(1 for verdict in verdicts if verdict.kind == "claimed")
    met = checked + claimed
    suffix = " (claimed)" if claimed and not checked else ""
    opening = f"**Needs you: a split.** #{issue} ran out of time, with {met} of {total} criteria met{suffix}."
    sentences = [opening]
    if checks_note:
        sentences.append(_with_full_stop(checks_note))
    if proposal is not None:
        sentences.append(f"Read the proposed split below, then say yes with `dev-org approve {issue}`.")
    lines = _wrap_lines(" ".join(sentences))

    attempt_sentences: list[str] = []
    if attempt is not None and when is not None:
        attempt_sentences.append(f"Attempt {attempt} ran out of time on {_when(when)}.")
    elif when is not None:
        attempt_sentences.append(f"It ran out of time on {_when(when)}.")
    if pr is not None:
        attempt_sentences.append(f"Its work is kept in draft pull request #{pr}.")
    attempt_sentences.append(f"Nothing runs on #{issue} before you answer.")
    lines.append("")
    lines.extend(_wrap_lines(" ".join(attempt_sentences)))

    if verdicts:
        lines.append("")
        lines.extend(_verdict_lines(verdicts))

    lines.append("")
    lines.extend(_proposal_lines(proposal, issue=issue, pr=pr, priority=priority))

    lines.append("")
    lines.extend(_wrap_lines("To split another way: edit the issues yourself, then take off `needs:split`."))
    if proposal is not None:
        lines.append("")
        lines.append("Say yes on the hub:")
        lines.append("")
        lines.append(f"    dev-org approve {issue}")
        lines.append("")
        block = json.dumps(proposal_to_dict(proposal), indent=2, ensure_ascii=False)
        lines.extend(["```json", *block.splitlines(), "```", ""])
    lines.append(SPLIT_MARKER)
    return "\n".join(lines) + "\n"


def post_timeout_split_note(  # noqa: PLR0913 - the reaction's own facts; keyword-only callers
    board: CommentBoard,
    *,
    issue: int,
    verdicts: Sequence[CriterionVerdict],
    proposal: SplitProposal | None = None,
    pr: int | None = None,
    priority: int | None = None,
    attempt: int | None = None,
    when: datetime | None = None,
    checks_note: str | None = None,
) -> PostResult:
    """React to a time-out: validate the answer, write BOARD-E8, label the issue.

    The delivery surface owns the time-out and the draft pull request
    (DEL-R12); this is the reaction to it. A proposal that does not meet
    BOARD-R29 is refused before anything is written -- no comment, no
    label. A meeting proposal (or ``None``, when the engine gave none)
    is written through the comment writer, so ``needs:split`` lands on
    the issue in the same step as the note (BOARD-R23). From that
    moment the selector starts no further attempt on the issue until
    ``dev-org approve`` carries the proposal out (BOARD-R28).
    """
    if proposal is not None:
        form = parse_slice(str(board.read_issue(str(issue)).get("body") or ""))
        validate_proposal(proposal, issue=issue, total_criteria=len(form.criteria))
    body = render_timeout_split_note(
        issue=issue,
        verdicts=verdicts,
        proposal=proposal,
        pr=pr,
        priority=priority,
        attempt=attempt,
        when=when,
        checks_note=checks_note,
    )
    return post_split_note(board, issue, body=body)


# -- the proposal step and the proactive flag (BOARD-R49, BOARD-R52) --------


@dataclass(frozen=True)
class LargeSlice:
    """One open delivery dev-org asks the operator to split, and why."""

    external_id: str
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class SplitFlag:
    """What the proactive pass did with one large delivery.

    ``status`` is ``flagged`` (the split note was written), ``proposed``
    (the note carries an engine's proposal), or ``renamed`` (a title over
    the limit was shortened instead, and its old words were kept in a
    comment).
    """

    external_id: str
    status: str
    reasons: tuple[str, ...] = ()


def large_slice_reasons(*, title: str, body: str) -> tuple[str, ...]:
    """The BOARD-R5 counts a large open delivery breaks, in reading order.

    An issue over the upper counts of BOARD-R5 -- more than three criteria,
    more than eight expected files, or a title over 60 characters -- is too
    much for one delivery (the 13 December split of #646). Empty when the
    issue is within every count, so an issue the operator kept whole is
    never proposed for a split.
    """
    reasons: list[str] = []
    form = parse_slice(body)
    if len(form.criteria) > MAX_CRITERIA:
        reasons.append(f"{len(form.criteria)} acceptance criteria (a slice keeps at most {MAX_CRITERIA})")
    if len(form.expected_files) > MAX_EXPECTED_FILES:
        reasons.append(
            f"{len(form.expected_files)} expected files (a slice keeps at most {MAX_EXPECTED_FILES})"
        )
    if len(title) > MAX_TITLE_CHARS:
        reasons.append(f"a title of {len(title)} characters (a slice keeps at most {MAX_TITLE_CHARS})")
    return tuple(reasons)


def render_ask_split_note(
    issue: int,
    *,
    proposal: SplitProposal | None,
    first_paragraph: str,
    priority: int | None = None,
) -> str:
    """The ``split`` note of BOARD-R49 for an issue none has delivered yet.

    It opens on the ``first_paragraph`` (why dev-org asks), says that nothing
    runs on the issue before the operator answers, lists the proposal part by
    part (or ``No split is proposed.``), and closes with the exact way to say
    yes. The BOARD-E16 object rides in a ``json`` fence before the hidden
    line, the form ``dev-org approve`` reads back (BOARD-R30).
    """
    lines = _wrap_lines(first_paragraph)
    lines.append("")
    lines.extend(_wrap_lines(f"Nothing runs on #{issue} before you answer."))
    lines.append("")
    lines.extend(_proposal_lines(proposal, issue=issue, pr=None, priority=priority))
    lines.append("")
    lines.extend(_wrap_lines("To split another way: edit the issues yourself, then take off `needs:split`."))
    if proposal is not None:
        lines.append("")
        lines.append("Say yes on the hub:")
        lines.append("")
        lines.append(f"    dev-org approve {issue}")
        lines.append("")
        block = json.dumps(proposal_to_dict(proposal), indent=2, ensure_ascii=False)
        lines.extend(["```json", *block.splitlines(), "```", ""])
    lines.append(SPLIT_MARKER)
    return "\n".join(lines) + "\n"


def propose_a_split(
    board: CommentBoard,
    issue: int,
    *,
    propose: Callable[[], SplitProposal | None],
    first_paragraph: str,
    priority: int | None = None,
) -> PostResult:
    """Ask the operator for a split: one note, from the engine's proposal.

    ``propose`` is the engine session the caller wires (a stand-in in a
    test); this function only validates its answer against BOARD-R29 and
    writes the note. It writes at most one note on the issue: once a split
    note or an ``answered`` note stands, a later call writes nothing, so
    dev-org never asks the same question twice. ``needs:split`` lands on the
    issue in the same step as the note (BOARD-R23).
    """
    comments = board.issue_comments(str(issue))
    if any(SPLIT_MARKER in comment or ANSWERED_MARKER in comment for comment in comments):
        return PostResult(posted=False, kind=SPLIT, reason="already_offered")
    proposal = propose()
    if proposal is not None:
        form = parse_slice(str(board.read_issue(str(issue)).get("body") or ""))
        validate_proposal(proposal, issue=issue, total_criteria=len(form.criteria))
    body = render_ask_split_note(
        issue=issue, proposal=proposal, first_paragraph=first_paragraph, priority=priority
    )
    return post_split_note(board, issue, body=body)


def waiting_for_split_reason(external_id: str) -> str:
    """Why an issue carrying ``needs:split`` waits, and the exact way to answer.

    BOARD-R9 and BOARD-R28 hold an issue that ran out of time (or that the
    operator asked to split) until ``dev-org approve`` carries the newest
    proposal out. This is the reason the readiness report names, ending with
    the one command that answers it, so the operator knows what to do from
    the line alone (GIT-R12, t-GH-790).
    """
    return f"it waits for the owner to answer its split: dev-org approve {external_id}"


def splits_to_offer(board: CommentBoard, issues: Sequence[BoardIssue]) -> list[LargeSlice]:
    """The open deliveries dev-org should offer a split for, once each.

    A delivery is offered when it is not an epic, does not already carry
    ``needs:split``, has no delivery in flight (no open PR, no branch), no
    split note already stands on it (so the operator keeping an earlier
    offer whole is respected), and it breaks a count of BOARD-R5. An issue
    the operator kept whole -- within every count -- is never offered.
    """
    offered: list[LargeSlice] = []
    for issue in issues:
        labels = set(issue.labels)
        if "type:epic" in labels:
            continue
        if NEEDS_SPLIT_LABEL in labels:
            continue
        if issue.has_open_pr or issue.has_branch:
            continue
        comments = board.issue_comments(str(issue.external_id))
        if any(SPLIT_MARKER in comment or ANSWERED_MARKER in comment for comment in comments):
            continue
        reasons = large_slice_reasons(title=issue.title, body=issue.body)
        if reasons:
            offered.append(LargeSlice(external_id=issue.external_id, reasons=reasons))
    return offered


def _only_title_reason(
    reasons: Sequence[str],
    *,
    title: str,
) -> bool:
    """Whether the one broken count of BOARD-R5 is the title's length.

    ``large_slice_reasons`` appends one reason per broken count, so exactly
    one reason on an issue whose title is over the limit can only be the
    title's. A long title alone is mended, not split (t-GH-824).
    """
    return len(reasons) == 1 and len(title) > MAX_TITLE_CHARS


def render_renamed_title_comment(*, issue: int, old_title: str, new_title: str) -> str:
    """The comment that keeps an issue's old title when dev-org shortens it.

    A title over the limit is the one count of BOARD-R5 that is no reason
    for a split: dev-org writes a shorter one instead (t-GH-824). This
    comment is the undo path of that change: the old title stands in full,
    the new one is named, and the one line that reverts is stated, so a
    person can rename the issue back without reading anything else.
    """
    lines = _wrap_lines(
        f"**Renamed.** #{issue}'s title was over {MAX_TITLE_CHARS} characters, "
        "so dev-org shortened it to keep the size check."
    )
    lines.append("")
    lines.extend(_wrap_lines(f'The old title was: "{old_title}"'))
    lines.extend(_wrap_lines(f"The title is now: {new_title}"))
    lines.append("")
    lines.extend(_wrap_lines("To undo: set the title back to the old one above."))
    lines.append(RENAMED_MARKER)
    return "\n".join(lines) + "\n"


def _try_shorten_title(
    board: CommentBoard,
    issue: BoardIssue,
    reasons: Sequence[str],
    shorten_title: Callable[[str], str | None] | None,
) -> str | None:
    """The shorter title dev-org wrote for a title-only large issue, or None.

    When the title alone breaks the size check and an engine is wired, the
    engine's shorter title is written and the old one is kept in a comment,
    so the issue stays whole and pickable. None when there is no engine,
    the engine cannot shorten (None, still too long, empty or unchanged),
    or the issue breaks another count too -- then the issue is split as
    before, with ``needs:split`` and the reason.
    """
    if not _only_title_reason(reasons, title=str(issue.title)):
        return None
    if shorten_title is None:
        return None
    old = str(issue.title)
    candidate = shorten_title(old)
    if not isinstance(candidate, str):
        return None
    candidate = candidate.strip()
    if not candidate or len(candidate) > MAX_TITLE_CHARS or candidate == old:
        return None
    board.update_issue(issue.external_id, {"title": candidate})
    board.add_issue_comment(
        issue.external_id,
        render_renamed_title_comment(issue=int(issue.external_id), old_title=old, new_title=candidate),
    )
    return candidate


def flag_split_needs(
    board: CommentBoard,
    issues: Sequence[BoardIssue],
    *,
    propose: Callable[[str], SplitProposal | None] | None = None,
    shorten_title: Callable[[str], str | None] | None = None,
) -> list[SplitFlag]:
    """Mark every large open delivery once, writing its proposal note when asked.

    The proactive half of BOARD-R52, together with BOARD-R49's proposal step:
    for every open delivery that carries ``needs:split`` -- set by the
    operator, or added here because it breaks a count of BOARD-R5 -- dev-org
    writes the one ``split`` note, and adds ``needs:split`` itself only when
    it made the decision (so the operator's own label is never re-added).
    ``propose`` maps an issue's external id string to the engine's proposal
    or ``None``; without one the note still stands, saying ``No split is
    proposed.`` so the offer is remembered even though the operator must then
    split by hand. A durable marker must always stand, or the operator taking
    the label off would let dev-org ask the same question again
    (ADR-DEV-029). Returns one :class:`SplitFlag` per issue it acted on.

    One count of BOARD-R5 is mended rather than split (t-GH-824): when the
    title alone breaks the size check and ``shorten_title`` (a callable the
    caller wires to a session -- a stand-in in a test) returns a title of at
    most 60 characters, dev-org writes that title and keeps the old one in a
    comment, and never sets ``needs:split``. An issue whose title the engine
    cannot shorten falls through and is flagged as before, with the reason.
    An issue the operator marked with ``needs:split`` is never renamed: their
    label is a request for a split, which dev-org respects.
    """
    offered_ids = {slice_offer.external_id for slice_offer in splits_to_offer(board, issues)}
    flags: list[SplitFlag] = []
    for issue in issues:
        labels = set(issue.labels)
        if "type:epic" in labels or issue.has_open_pr or issue.has_branch:
            continue
        external_id = issue.external_id
        if not external_id.isdigit():
            continue
        comments = board.issue_comments(str(external_id))
        if any(SPLIT_MARKER in comment or ANSWERED_MARKER in comment for comment in comments):
            continue
        number = int(external_id)
        reasons = large_slice_reasons(title=issue.title, body=issue.body)
        self_flag = external_id in offered_ids
        operator_ask = NEEDS_SPLIT_LABEL in labels
        if not self_flag and not operator_ask:
            continue  # the operator kept it whole; dev-org never offers a split
        if self_flag and not operator_ask:
            shortened = _try_shorten_title(board, issue, reasons, shorten_title)
            if shortened is not None:
                flags.append(SplitFlag(external_id=external_id, status="renamed", reasons=reasons))
                continue
        if self_flag:
            board.add_issue_label(external_id, NEEDS_SPLIT_LABEL)
        paragraph = _operator_ask_paragraph(number) if operator_ask else _offer_paragraph(number, reasons)
        if propose is not None:
            paragraph = paragraph + (
                f" Read the proposed split below, then say yes with `dev-org approve {number}`."
            )
            result = propose_a_split(
                board,
                number,
                propose=functools.partial(propose, external_id),
                first_paragraph=paragraph,
            )
            status = "proposed" if result.posted else "flagged"
        else:
            post_split_note(
                board,
                number,
                body=render_ask_split_note(number, proposal=None, first_paragraph=paragraph),
            )
            status = "flagged"
        flags.append(SplitFlag(external_id=external_id, status=status, reasons=reasons))
    return flags


def _offer_paragraph(issue: int, reasons: Sequence[str]) -> str:
    """The opening of a proactive split note: the counts the issue breaks."""
    joined = "; ".join(reasons)
    return f"**Needs you: a split.** #{issue} has too much work for one slice to finish: {joined}."


def _operator_ask_paragraph(issue: int) -> str:
    """The opening of the note for an issue the operator asked to split."""
    return f"**Needs you: a split.** The operator asked for a split of #{issue}."


# -- splitting on delivery evidence (an issue that ends unfinished twice) ---


@dataclass(frozen=True)
class AttemptEnding:
    """How one delivery of an issue ended, read from dev-org's own trace.

    ``finished`` is True when the delivery merged and the issue was done,
    and False when the attempt ended with the work unfinished (a draft, a
    partial, a time-out). ``unmet`` numbers the acceptance criteria the
    unfinished attempt still had open, when the trace records them, and
    ``owner_run`` the subset of those that need something outside the
    delivery's machine -- a second machine, or the owner's hands -- so
    dev-org can ask the owner to do that part (BOARD-R49). The caller
    builds these from the concrete log records; this module never reads a
    log file (ADR-DEV-012).
    """

    finished: bool
    unmet: tuple[int, ...] = ()
    owner_run: tuple[int, ...] = ()


#: How many times the same issue must end unfinished in a row before dev-org
#: asks for a split on the evidence, instead of spending a third attempt.
#: The 15 December night left one issue attempted six times, every attempt a
#: partial draft; the evidence was there after the second (t-GH-909).
UNFINISHED_IN_A_ROW = 2


def split_unfinished_reasons(endings: Sequence[AttemptEnding]) -> tuple[str, ...]:
    """The evidence that an issue ended unfinished ``UNFINISHED_IN_A_ROW`` times.

    ``endings`` is the issue's own delivery history, newest last. When the
    last two attempts both finished nothing -- each ended with work still in
    a draft -- dev-org acts on the evidence itself instead of picking the
    issue a third time: the note names how the attempts ended and, when the
    newest record saw them, which criteria were still unmet. Empty when the
    issue has not ended unfinished two in a row, so a delivery that finished,
    or that only failed once, is never asked to split on this evidence.
    """
    if len(endings) < UNFINISHED_IN_A_ROW:
        return ()
    last_two = endings[-UNFINISHED_IN_A_ROW:]
    if any(ending.finished for ending in last_two):
        return ()
    count = 0
    for ending in reversed(endings):
        if ending.finished:
            break
        count += 1
    reasons = [
        (
            f"it ended unfinished {_word_number(count)} times in a row, "
            f"the last {_word_number(UNFINISHED_IN_A_ROW)} attempts each left the work in a draft"
        )
    ]
    newest = last_two[-1]
    if newest.unmet:
        reasons.append("still unmet in the last draft: criterion " + _list_criteria(newest.unmet))
    if newest.owner_run:
        reasons.append(
            "owner-run (needs a machine or hands dev-org cannot reach): criterion "
            + _list_criteria(newest.owner_run)
        )
    return tuple(reasons)


#: Words in a criterion that say it needs something outside the delivery's
#: own machine -- a second machine, real hardware, or the owner's hands --
#: so an engine in one workspace can never check it (BOARD-R49).
_OWNER_RUN_WORDS = re.compile(
    r"\b(second|another|other|remote|real|physical) (machine|host|computer|device)s?\b"
    r"|\bowner'?s (own )?(hands?|machine|laptop|phone)\b"
    r"|\bby hand\b|\bon (real )?hardware\b|\bhardware night\b",
    re.IGNORECASE,
)


def owner_run_criteria(criteria: Sequence[Criterion]) -> tuple[int, ...]:
    """The numbers of the open criteria only the owner can carry out.

    A criterion whose own words name a second machine, real hardware or the
    owner's hands cannot be checked inside the delivery's workspace, so the
    split note names it as an owner-run part of its own. Ticked criteria are
    already done and never named.
    """
    return tuple(c.n for c in criteria if not c.ticked and _OWNER_RUN_WORDS.search(c.text))


def _list_criteria(numbers: Sequence[int]) -> str:
    """A small list of criterion numbers as ``1 and 3`` or ``1, 2 and 3``."""
    names = [str(number) for number in numbers]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def render_evidence_split_note(  # noqa: PLR0913 - the note's own facts; keyword-only callers
    issue: int,
    *,
    first_paragraph: str,
    reasons: Sequence[str],
    owner_run: Sequence[int] = (),
    proposal: SplitProposal | None = None,
    priority: int | None = None,
) -> str:
    """The ``split`` note of BOARD-R49 for an issue the evidence asks to split.

    Like :func:`render_ask_split_note` it opens on why dev-org asks (here:
    the repeated unfinished endings, drawn from ``reasons``), says nothing
    runs on the issue before the owner answers, lists the proposal part by
    part and closes with the way to say yes. A criterion the last unfinished
    draft showed only the owner can reach (``owner_run``: a second machine,
    the owner's hands) is named as an owner-run part of its own, so the
    proposal says plainly that dev-org cannot carry that part out. The
    BOARD-E16 object rides in a ``json`` fence before the hidden line, as
    ``dev-org approve`` reads it.
    """
    lines = _wrap_lines(first_paragraph)
    lines.append("")
    lines.extend(_wrap_lines(f"Nothing runs on #{issue} before you answer."))
    lines.append("")
    lines.extend(_wrap_lines("Evidence: " + " ".join(reasons)))
    if owner_run:
        lines.append("")
        lines.extend(
            _wrap_lines(
                "An owner-run part: criteria " + _list_criteria(owner_run) + ". "
                "You run it on your own machine; dev-org does not pick it."
            )
        )
    lines.append("")
    lines.extend(_proposal_lines(proposal, issue=issue, pr=None, priority=priority))
    lines.append("")
    lines.extend(_wrap_lines("To split another way: edit the issues yourself, then take off `needs:split`."))
    if proposal is not None:
        lines.append("")
        lines.append("Say yes on the hub:")
        lines.append("")
        lines.append(f"    dev-org approve {issue}")
        lines.append("")
        block = json.dumps(proposal_to_dict(proposal), indent=2, ensure_ascii=False)
        lines.extend(["```json", *block.splitlines(), "```", ""])
    lines.append(SPLIT_MARKER)
    return "\n".join(lines) + "\n"


def flag_split_on_evidence(
    board: CommentBoard,
    issues: Sequence[BoardIssue],
    *,
    endings: Mapping[str, Sequence[AttemptEnding]],
    propose: Callable[[str], SplitProposal | None] | None = None,
) -> list[SplitFlag]:
    """Ask for a split of every issue that ended unfinished twice in a row.

    The evidence half of BOARD-R52, beside the count-based ``flag_split_needs``:
    for every open delivery whose delivery history (``endings``, keyed by
    external id) shows the last two attempts both ended with the work still
    in a draft, dev-org adds ``needs:split``, takes the ready label off, and
    writes the one ``split`` note -- so the selector starts no third delivery
    of it. ``propose`` maps an issue's external id to its proposal or ``None``,
    exactly as in :func:`flag_split_needs`; without one the note still stands,
    saying ``No split is proposed.``. An issue already carrying ``needs:split``
    or a split note is never asked again (ADR-DEV-029); the durable
    ``devorg:split`` note is the memory that the offer was made. Returns one
    :class:`SplitFlag` per issue it acted on.
    """
    flags: list[SplitFlag] = []
    for issue in issues:
        external_id = issue.external_id
        if not external_id.isdigit():
            continue
        labels = set(issue.labels)
        if "type:epic" in labels or issue.has_open_pr or issue.has_branch:
            continue
        if NEEDS_SPLIT_LABEL in labels:
            continue
        comments = board.issue_comments(str(external_id))
        if any(SPLIT_MARKER in comment or ANSWERED_MARKER in comment for comment in comments):
            continue
        history = endings.get(external_id)
        if not history:
            continue
        if not split_unfinished_reasons(history):
            continue
        number = int(external_id)
        owner_run = _owner_run_of(board, external_id, history)
        if owner_run and not history[-1].owner_run:
            history = [*history[:-1], replace(history[-1], owner_run=owner_run)]
        reasons = split_unfinished_reasons(history)
        board.add_issue_label(external_id, NEEDS_SPLIT_LABEL)
        board.remove_issue_label(external_id, READY_LABEL)
        status = _write_evidence_ask(
            board, number, external_id=external_id, reasons=reasons, owner_run=owner_run, propose=propose
        )
        flags.append(SplitFlag(external_id=external_id, status=status, reasons=reasons))
    return flags


def _owner_run_of(board: CommentBoard, external_id: str, history: Sequence[AttemptEnding]) -> tuple[int, ...]:
    """The owner-run criteria: the newest the trace named, else the issue's own words."""
    for ending in reversed(history):
        if not ending.finished and ending.owner_run:
            return ending.owner_run
    form = parse_slice(str(board.read_issue(str(external_id)).get("body") or ""))
    return owner_run_criteria(form.criteria)


def _write_evidence_ask(  # noqa: PLR0913 - the note's facts plus the producer seam
    board: CommentBoard,
    number: int,
    *,
    external_id: str,
    reasons: Sequence[str],
    owner_run: Sequence[int],
    propose: Callable[[str], SplitProposal | None] | None,
) -> str:
    """Write one evidence split note and answer whether a proposal rode on it.

    ``propose`` maps an issue's external id to a proposal the producer built,
    or ``None`` when dev-org asked with no proposal (the note then says so and
    asks the owner to split by hand). A proposal that does not meet BOARD-R29
    is refused before anything is written -- no comment, no label.
    """
    paragraph = _evidence_paragraph(number, reasons)
    if propose is None:
        body = render_evidence_split_note(
            number,
            first_paragraph=paragraph,
            reasons=reasons,
            owner_run=owner_run,
            proposal=None,
        )
        post_split_note(board, number, body=body)
        return "flagged"
    proposal = propose(external_id)
    if proposal is not None:
        form = parse_slice(str(board.read_issue(str(external_id)).get("body") or ""))
        validate_proposal(proposal, issue=number, total_criteria=len(form.criteria))
    body = render_evidence_split_note(
        number,
        first_paragraph=paragraph,
        reasons=reasons,
        owner_run=owner_run,
        proposal=proposal,
    )
    result = post_split_note(board, number, body=body)
    return "proposed" if result.posted else "flagged"


def _evidence_paragraph(issue: int, reasons: Sequence[str]) -> str:
    """The opening of an evidence split note: the repeated unfinished endings."""
    return f"**Needs you: a split.** #{issue} ran out of time again and again. {reasons[0]}."


# -- carrying a proposal out (BOARD-R30) -----------------------------------


def _labels_of(raw: object) -> tuple[str, ...]:
    """An issue's label names from a board row (names or API objects)."""
    if not isinstance(raw, list):
        return ()
    labels: list[str] = []
    for item in raw:
        if isinstance(item, str):
            labels.append(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            labels.append(str(item["name"]))
    return tuple(labels)


def _existing_slices(board: SplitBoard, issue: int) -> dict[int, int]:
    """Part numbers already created for this issue, found by hidden marker."""
    found: dict[int, int] = {}
    for raw in board.fetch_changes():
        body = str(raw.get("body") or "")
        for source, part in _SPLIT_SLICE.findall(body):
            if int(source) == issue:
                found[int(part)] = int(str(raw.get("external_id") or "0"))
    return found


def _criteria_texts(
    board: SplitBoard,
    issue: int,
    proposal: SplitProposal,
    existing: Mapping[int, int],
    total: int,
) -> dict[int, str]:
    """Criterion texts by number, from the issue and any slice already made.

    On a resume after the old body was already rewritten, the moved
    criteria texts live only in the slices an earlier run created; reading
    them back (in part order) restores the word-for-word text without ever
    guessing it.
    """
    texts: dict[int, str] = {}
    old = board.read_issue(str(issue))
    for criterion in parse_slice(str(old.get("body") or "")).criteria:
        texts[criterion.n] = criterion.text
    for part in proposal.parts:
        number = existing.get(part.part)
        if number is None:
            continue
        made = parse_slice(str(board.read_issue(str(number)).get("body") or ""))
        for criteria_number, made_criterion in zip(part.criteria, made.criteria, strict=False):
            if criteria_number in texts and texts[criteria_number] != made_criterion.text:
                msg = f"criterion {criteria_number} reads two ways on #{issue} and #{number}"
                raise SplitError(msg)
            texts.setdefault(criteria_number, made_criterion.text)
    del total  # the caller checks coverage; texts for unmade parts must exist there
    return texts


def carry_out_split(  # noqa: C901, PLR0912, PLR0915 - the whole carry-out walk; split into helpers by a later refactor
    board: SplitBoard,
    issue_number: str | int,
    *,
    now: datetime,
    dry_run: bool = False,
) -> ApproveResult:
    """Carry out the newest split proposal of one issue, exactly once.

    Reads the issue and its comments, takes the newest ``devorg:split``
    proposal, and -- in BOARD-R30's order -- creates each new slice,
    rewrites the old issue's criteria with a line naming what moved,
    writes the ``answered`` comment, and takes ``needs:split`` off the
    issue and its pull request. An umbrella no part keeps also loses
    ``ready`` and gains the ``## Split into`` list. A part already created
    (found by its hidden marker) is not created twice, so a run that
    stopped in the middle goes on where it stopped, and a run after a
    finished carry-out writes nothing at all. With ``dry_run`` nothing is
    written: the result names the parts that would be created.

    Raises :class:`SplitError` -- changing nothing -- when no proposal is
    proposed, when the proposal does not cover the issue, when a delivery
    of the issue is in flight, or when a new slice would have no files.
    """
    issue = int(str(issue_number).removeprefix("#"))
    old = board.read_issue(str(issue))
    old_body = str(old.get("body") or "")
    old_labels = _labels_of(old.get("labels"))
    milestone_raw = old.get("milestone")
    milestone = str(milestone_raw) if isinstance(milestone_raw, str) and milestone_raw else None
    comments = board.issue_comments(str(issue))
    newest = newest_proposal(comments)
    if newest is None:
        msg = f"no split is proposed for #{issue}; split it by hand"
        raise SplitError(msg)
    proposal, proposal_index = newest
    existing = _existing_slices(board, issue)
    created_known = {part: existing[part] for part in existing if any(p.part == part for p in proposal.parts)}
    if any(ANSWERED_MARKER in comment for comment in comments[proposal_index + 1 :]):
        kept = next((p.part for p in proposal.parts if p.issue == issue), None)
        return ApproveResult(
            status="already_done",
            issue=issue,
            created=tuple(sorted(created_known.items())),
            kept_part=kept,
            umbrella=proposal.kind == "split" and kept is None,
        )

    form = parse_slice(old_body)
    texts = _criteria_texts(board, issue, proposal, existing, len(form.criteria))
    total = max([len(form.criteria), *(n for p in proposal.parts for n in p.criteria), 0])
    for part in proposal.parts:
        for number in part.criteria:
            if number not in texts:
                msg = f"criterion {number} of #{issue} cannot be read word for word"
                raise SplitError(msg)
    validate_proposal(
        proposal,
        issue=issue,
        total_criteria=total,
        target_rules=proposal.target_rules or tuple(rule for part in proposal.parts for rule in part.rules),
    )
    kept_part = next((p.part for p in proposal.parts if p.issue == issue), None)
    umbrella = proposal.kind == "split" and kept_part is None

    pr_row = board.open_pr_for_issue(str(issue))
    pr_number: int | None = None
    pr_labels: tuple[str, ...] = ()
    if pr_row is not None:
        pr_text = str(pr_row.get("number") or "")
        pr_number = int(pr_text) if pr_text.isdigit() else None
        pr_labels = _labels_of(pr_row.get("labels"))
        awaiting_split = bool(pr_row.get("draft")) and NEEDS_SPLIT_LABEL in pr_labels
        if not awaiting_split:
            msg = (
                f"a delivery of #{issue} is in flight (pull request #{pr_text}); "
                "a split never runs while a delivery is in flight"
            )
            raise SplitError(msg)
    if proposal.pr is not None and pr_number is None:
        pr_number = proposal.pr

    # Preflight: every new slice must have a title (validated) and files,
    # resolved before anything is created, so a run never starts and stops
    # on a part it cannot make.
    files_by_part: dict[int, tuple[str, ...]] = {}
    for part in proposal.parts:
        if part.issue == issue:
            continue
        files = part.expected_files or form.expected_files
        if not files:
            msg = f"part {part.part} names no expected files, and #{issue} lists none to copy"
            raise SplitError(msg)
        files_by_part[part.part] = files

    new_parts = [p.part for p in proposal.parts if p.issue != issue]
    if dry_run:
        return ApproveResult(
            status="planned",
            issue=issue,
            planned_parts=tuple(new_parts),
            kept_part=kept_part,
            umbrella=umbrella,
            pr=pr_number,
        )

    if proposal.kind == "finish":
        if pr_number is not None:
            board.mark_pr_ready(str(pr_number))
        board.add_issue_comment(
            str(issue),
            render_answered_comment(
                issue=issue, proposal=proposal, created={}, kept_part=None, pr=pr_number, when=now
            ),
        )
        _remove_labels(board, str(issue), old_labels, (NEEDS_SPLIT_LABEL,))
        if pr_number is not None:
            _remove_labels(board, str(pr_number), pr_labels, (NEEDS_SPLIT_LABEL,))
        return ApproveResult(status="carried_out", issue=issue, kept_part=kept_part, pr=pr_number)

    created: dict[int, int] = dict(created_known)
    titles: dict[int, str] = {issue: str(old.get("title") or "")}
    for part in proposal.parts:
        if part.title:
            titles[part.part] = part.title
    for part in proposal.parts:
        if part.issue == issue or part.part in created:
            if part.part in created and part.title is None:
                made_title = str(board.read_issue(str(created[part.part])).get("title") or "")
                titles[created[part.part]] = made_title
            continue
        depends = _resolved_depends(part, created, titles, board)
        body = render_slice_body(
            issue=issue,
            total_criteria=total,
            epic=form.epic,
            part=part,
            criteria_texts=texts,
            depends_on=depends,
            expected_files=files_by_part[part.part],
            when=now,
        )
        slice_number = board.create_issue(
            title=part.title or "",
            body=body,
            labels=labels_for_new_slice(old_labels),
            milestone=milestone,
        )
        created[part.part] = int(slice_number)
        titles[int(slice_number)] = part.title or ""

    kept_criteria: tuple[Criterion, ...] = ()
    if kept_part is not None:
        kept_slice = next(p for p in proposal.parts if p.part == kept_part)
        ticked = {criterion.n: criterion.ticked for criterion in form.criteria}
        kept_criteria = tuple(
            Criterion(n=number, ticked=ticked.get(number, False), text=texts[number])
            for number in kept_slice.criteria
        )
    moved = tuple((part.criteria, created[part.part]) for part in proposal.parts if part.issue != issue)
    split_into = (
        tuple((created[part.part], part.title or "") for part in proposal.parts if part.issue != issue)
        if umbrella
        else None
    )
    new_body = rewrite_after_split(old_body, kept=kept_criteria, moved=moved, split_into=split_into)
    if new_body != old_body:
        board.update_issue(str(issue), {"body": new_body})
    board.add_issue_comment(
        str(issue),
        render_answered_comment(
            issue=issue,
            proposal=proposal,
            created=created,
            kept_part=kept_part,
            pr=pr_number,
            when=now,
        ),
    )
    remove = (NEEDS_SPLIT_LABEL, READY_LABEL) if umbrella else (NEEDS_SPLIT_LABEL,)
    _remove_labels(board, str(issue), old_labels, remove)
    if pr_number is not None:
        _remove_labels(board, str(pr_number), pr_labels, (NEEDS_SPLIT_LABEL,))
    return ApproveResult(
        status="carried_out",
        issue=issue,
        created=tuple(sorted(created.items())),
        kept_part=kept_part,
        umbrella=umbrella,
        pr=pr_number,
    )


def _resolved_depends(
    part: SplitPart,
    created: Mapping[int, int],
    titles: dict[int, str],
    board: SplitBoard,
) -> tuple[tuple[int, str | None], ...]:
    """A part's dependencies as issue numbers with titles, resolved in order."""
    resolved: list[tuple[int, str | None]] = []
    numbers = [*part.depends_on, *(created[p] for p in part.depends_on_parts if p in created)]
    for number in numbers:
        title = titles.get(number)
        if title is None:
            title = str(board.read_issue(str(number)).get("title") or "") or None
            titles[number] = title or ""
        resolved.append((number, title or None))
    return tuple(resolved)


def _remove_labels(board: SplitBoard, number: str, current: tuple[str, ...], remove: Iterable[str]) -> None:
    """Take labels off an issue or PR, writing only when something changes."""
    dropping = set(remove)
    remaining = tuple(label for label in current if label not in dropping)
    if remaining != current:
        board.set_issue_labels(number, remaining)


__all__ = [
    "ANSWERED_MARKER",
    "MAX_CRITERIA",
    "MAX_EXPECTED_FILES",
    "MAX_TITLE_CHARS",
    "MIN_CRITERIA",
    "NEEDS_SPLIT_LABEL",
    "READY_LABEL",
    "RENAMED_MARKER",
    "SPLIT_MARKER",
    "UNFINISHED_IN_A_ROW",
    "ApproveResult",
    "AttemptEnding",
    "LargeSlice",
    "PartGroup",
    "SplitBoard",
    "SplitError",
    "SplitFlag",
    "SplitPart",
    "SplitProposal",
    "build_surface_proposal",
    "carry_out_split",
    "flag_split_needs",
    "flag_split_on_evidence",
    "labels_for_new_slice",
    "large_slice_reasons",
    "newest_proposal",
    "owner_run_criteria",
    "parse_proposal_comment",
    "post_timeout_split_note",
    "proposal_from_dict",
    "proposal_to_dict",
    "propose_a_split",
    "render_answered_comment",
    "render_ask_split_note",
    "render_evidence_split_note",
    "render_proposal_comment",
    "render_renamed_title_comment",
    "render_slice_body",
    "render_timeout_split_note",
    "split_slice_marker",
    "split_unfinished_reasons",
    "splits_to_offer",
    "validate_proposal",
    "waiting_for_split_reason",
]
