"""The split proposal: its shape, parsing, validation and building (BOARD-E16).

A proposal breaks one too-large issue into parts (BOARD-R29): every
criterion stands in exactly one part, each part keeps two or three
criteria, and no parts depend in a circle. This module holds the proposal
objects, reads and writes the BOARD-E16 JSON object, finds the newest
proposal among an issue's comments, checks a proposal against BOARD-R29,
and builds one from a session's grouping of a surface page. Rendering the
comments and slice bodies is :mod:`dev_org.core.split.render`; carrying a
proposal out is :mod:`dev_org.core.split`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.core.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from dev_org.core.spec_surface import SpecSurface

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

_JSON_FENCE = re.compile(r"```json\n(.*?)```", re.DOTALL)


class SplitError(RuntimeError):
    """A split proposal cannot be carried out; the message says why."""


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
