"""The split proposal: its shape, parsing, validation and building (BOARD-E16).

A proposal breaks one too-large issue into parts (BOARD-R29): every
criterion stands in exactly one part, each part keeps two or three
criteria, and no parts depend in a circle. This module holds the proposal
objects, reads and writes the BOARD-E16 JSON object, finds the newest
proposal among an issue's comments, checks a proposal against BOARD-R29,
and builds one from a session's grouping of a surface page. Rendering the
comments and slice bodies is :mod:`dev_org.core.plan.slices.split.render`; carrying a
proposal out is :mod:`dev_org.core.plan.slices.split`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.model.backlog.backlog_groom import MAX_CRITERIA, MIN_CRITERIA
from dev_org.model.board.dependency_graph import DependencyGraph
from dev_org.model.names.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.core.plan.spec.spec_surface import SpecSurface

    _ProposalRule = Callable[["SplitProposal", "_Check"], list[str]]
    _FieldReader = Callable[[object], object]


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
    """A split proposal cannot be carried out; the message says why.

    ``step`` names the step of carrying out a split that refused, and
    ``rules`` the proposal rules that failed, so a failure points at the
    one named piece that stopped it.
    """

    def __init__(self, message: str, *, step: str | None = None, rules: tuple[str, ...] = ()) -> None:
        """Keep the message, the refusing step and the failed rule names."""
        super().__init__(message)
        self.step = step
        self.rules = rules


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


def _opt_str(value: object) -> str | None:
    """A string from a JSON value, or None when it is not one."""
    return value if isinstance(value, str) else None


#: The optional fields of a part and of a proposal, each with its reader. The
#: writer follows the same lists, in this order, so a field cannot be written
#: and then not read. A part's ``issue`` and ``depends_on`` are always written.
_PART_FIELDS: tuple[tuple[str, _FieldReader], ...] = (
    ("title", _opt_str),
    ("depends_on_parts", _ints),
    ("expected_files", _strs),
    ("keeps_pr", _opt_int),
    ("short_name", _opt_str),
    ("why", _opt_str),
    ("rules", _strs),
)
_PROPOSAL_FIELDS: tuple[tuple[str, _FieldReader], ...] = (
    ("surface", _opt_str),
    ("target_rules", _strs),
    ("attempt", _opt_int),
    ("pr", _opt_int),
    ("asked_at", _opt_str),
)


def _read_optional(
    data: Mapping[str, object], optional: Iterable[tuple[str, _FieldReader]]
) -> dict[str, Any]:
    """Every listed field read from a JSON object, absent ones as empty."""
    return {name: read(data.get(name)) for name, read in optional}


def _write_optional(
    source: SplitPart | SplitProposal, optional: Iterable[tuple[str, _FieldReader]]
) -> dict[str, object]:
    """The listed fields that are set, ready for JSON; None and an empty tuple are left out."""
    written: dict[str, object] = {}
    for name, _ in optional:
        value = getattr(source, name)
        if value is not None and value != ():
            written[name] = list(value) if isinstance(value, tuple) else value
    return written


def _part_from_dict(item: Mapping[str, Any]) -> SplitPart:
    """Read one part of a proposal; only its number is required."""
    return SplitPart(
        part=int(item["part"]),
        criteria=_ints(item.get("criteria")),
        issue=_opt_int(item.get("issue")),
        depends_on=_ints(item.get("depends_on")),
        **_read_optional(item, _PART_FIELDS),
    )


def _part_to_dict(part: SplitPart) -> dict[str, object]:
    """The BOARD-E16 object for one part."""
    return {
        "part": part.part,
        "issue": part.issue,
        "criteria": list(part.criteria),
        "depends_on": list(part.depends_on),
        **_write_optional(part, _PART_FIELDS),
    }


def proposal_from_dict(data: Mapping[str, object]) -> SplitProposal:
    """Read one BOARD-E16 proposal object; malformed input is a SplitError."""
    raw_parts = data.get("parts")
    items = raw_parts if isinstance(raw_parts, list) else []
    try:
        parts = tuple(_part_from_dict(item) for item in items if isinstance(item, dict))
    except (KeyError, TypeError, ValueError) as error:
        msg = f"the split proposal is malformed: {error}"
        raise SplitError(msg) from error
    return SplitProposal(
        kind=str(data.get("kind") or ""),
        parts=parts,
        **_read_optional(data, _PROPOSAL_FIELDS),
    )


def proposal_to_dict(proposal: SplitProposal) -> dict[str, object]:
    """The BOARD-E16 object for a proposal, ready to embed in a comment."""
    return {
        "kind": proposal.kind,
        "parts": [_part_to_dict(part) for part in proposal.parts],
        **_write_optional(proposal, _PROPOSAL_FIELDS),
    }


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
    graph = DependencyGraph.from_edges({part.part: part.depends_on_parts for part in parts})
    return graph.find_circle() is not None


@dataclass(frozen=True)
class _Check:
    """What every proposal rule reads besides the proposal itself."""

    issue: int
    total_criteria: int
    target_rules: tuple[str, ...]
    min_parts: int
    max_parts: int


def _kept_part(proposal: SplitProposal, issue: int) -> int | None:
    """The number of the part that keeps the issue, or None."""
    return next((p.part for p in proposal.parts if p.issue == issue), None)


def is_one_whole_part(proposal: SplitProposal, *, total_criteria: int) -> bool:
    """Whether the proposal is one part that takes every criterion: the issue as it stands (issue #4495)."""
    if len(proposal.parts) != 1:
        return False
    return sorted(proposal.parts[0].criteria) == list(range(1, total_criteria + 1))


def _rule_known_kind(proposal: SplitProposal, _check: _Check) -> list[str]:
    if proposal.kind in {"split", "finish"}:
        return []
    return [f"the proposal kind {proposal.kind!r} is neither split nor finish"]


def _rule_finish_keeps_issue(proposal: SplitProposal, _check: _Check) -> list[str]:
    if proposal.kind != "finish" or all(part.issue is not None for part in proposal.parts):
        return []
    return ["a finish proposal creates no new slice, so every part keeps the issue"]


def _rule_part_count(proposal: SplitProposal, check: _Check) -> list[str]:
    if check.min_parts <= len(proposal.parts) <= check.max_parts:
        return []
    count = len(proposal.parts)
    return [f"the proposal has {count} parts, not between {check.min_parts} and {check.max_parts}"]


def _rule_part_numbers(proposal: SplitProposal, _check: _Check) -> list[str]:
    numbers = sorted(part.part for part in proposal.parts)
    return [] if numbers == list(range(1, len(numbers) + 1)) else ["the part numbers are not 1..N in order"]


def _rule_criteria_per_part(proposal: SplitProposal, _check: _Check) -> list[str]:
    return [
        f"part {part.part} keeps {len(part.criteria)} criteria, not 2 or 3"
        for part in proposal.parts
        if not MIN_CRITERIA <= len(part.criteria) <= MAX_CRITERIA
    ]


def _rule_own_issue(proposal: SplitProposal, check: _Check) -> list[str]:
    return [
        f"part {part.part} names issue #{part.issue}, not #{check.issue} or a new slice"
        for part in proposal.parts
        if part.issue not in {None, check.issue}
    ]


def _rule_new_slice_title(proposal: SplitProposal, _check: _Check) -> list[str]:
    return [
        f"part {part.part} is a new slice with no title"
        for part in proposal.parts
        if part.issue is None and not (part.title or "").strip()
    ]


def _rule_title_length(proposal: SplitProposal, _check: _Check) -> list[str]:
    return [
        f"part {part.part} has a title over 60 characters ({len(part.title)})"
        for part in proposal.parts
        if part.title is not None and len(part.title) > MAX_TITLE_CHARS
    ]


def _rule_expected_files(proposal: SplitProposal, _check: _Check) -> list[str]:
    return [
        f"part {part.part} lists {len(part.expected_files)} expected files, at most 8"
        for part in proposal.parts
        if len(part.expected_files) > MAX_EXPECTED_FILES
    ]


def _rule_builds_on_issue(proposal: SplitProposal, check: _Check) -> list[str]:
    """Building on the part that keeps the issue means depending on the issue.

    The slice must say so, or the dependency is lost when the part numbers
    are resolved to issue numbers at carry-out (BOARD-R29).
    """
    kept = _kept_part(proposal, check.issue)
    if kept is None:
        return []
    return [
        f"part {part.part} builds on #{check.issue} but does not depend on it"
        for part in proposal.parts
        if part.part != kept and kept in part.depends_on_parts and check.issue not in part.depends_on
    ]


def _rule_kept_not_dependent(proposal: SplitProposal, check: _Check) -> list[str]:
    return [
        f"part {part.part} keeps #{check.issue} and also depends on it"
        for part in proposal.parts
        if part.issue == check.issue and check.issue in part.depends_on
    ]


def _rule_dependencies_exist(proposal: SplitProposal, _check: _Check) -> list[str]:
    numbers = {part.part for part in proposal.parts}
    errors: list[str] = []
    for part in proposal.parts:
        for dependency in part.depends_on_parts:
            if dependency == part.part:
                errors.append(f"part {part.part} depends on itself")
            elif dependency not in numbers:
                errors.append(f"part {part.part} depends on part {dependency}, which is not there")
    return errors


def _rule_first_part_whole(proposal: SplitProposal, _check: _Check) -> list[str]:
    first = next((part for part in proposal.parts if part.part == 1), None)
    if first is None or not first.depends_on_parts:
        return []
    return ["part 1 builds on another part; the first part is the thinnest whole"]


def _rule_one_kept_part(proposal: SplitProposal, check: _Check) -> list[str]:
    if sum(1 for part in proposal.parts if part.issue == check.issue) <= 1:
        return []
    return [f"more than one part keeps #{check.issue}"]


def _rule_no_circle(proposal: SplitProposal, _check: _Check) -> list[str]:
    return ["the parts depend on each other in a circle"] if _has_cycle(proposal.parts) else []


def _rule_criteria_covered(proposal: SplitProposal, check: _Check) -> list[str]:
    placed = (n for part in proposal.parts for n in part.criteria)
    return _coverage_errors(placed, range(1, check.total_criteria + 1), what="criterion")


def _rule_target_rules_covered(proposal: SplitProposal, check: _Check) -> list[str]:
    if not check.target_rules:
        return []
    return _coverage_errors(_claimed_rules(proposal), check.target_rules, what="rule")


def _rule_only_target_rules(proposal: SplitProposal, check: _Check) -> list[str]:
    foreign = set(_claimed_rules(proposal)) - set(check.target_rules)
    return [f"rule {rule} is not a target rule of the surface" for rule in sorted(foreign)]


def _claimed_rules(proposal: SplitProposal) -> list[str]:
    """Every target rule the parts claim, once per claim."""
    return [rule for part in proposal.parts for rule in part.rules]


#: Rules every proposal meets, by name: the name is what a refusal shows.
_ANY_KIND_RULES: tuple[tuple[str, _ProposalRule], ...] = (
    ("known-kind", _rule_known_kind),
    ("finish-keeps-issue", _rule_finish_keeps_issue),
)

#: Rules a ``split`` proposal meets on top (BOARD-R29, BOARD-R5, BOARD-R27).
_SPLIT_RULES: tuple[tuple[str, _ProposalRule], ...] = (
    ("part-count", _rule_part_count),
    ("part-numbers", _rule_part_numbers),
    ("criteria-per-part", _rule_criteria_per_part),
    ("own-issue", _rule_own_issue),
    ("new-slice-title", _rule_new_slice_title),
    ("title-length", _rule_title_length),
    ("expected-files", _rule_expected_files),
    ("builds-on-issue", _rule_builds_on_issue),
    ("kept-not-dependent", _rule_kept_not_dependent),
    ("dependencies-exist", _rule_dependencies_exist),
    ("first-part-whole", _rule_first_part_whole),
    ("one-kept-part", _rule_one_kept_part),
    ("no-circle", _rule_no_circle),
    ("criteria-covered", _rule_criteria_covered),
    ("target-rules-covered", _rule_target_rules_covered),
    ("only-target-rules", _rule_only_target_rules),
)

#: The name of every proposal rule, in the order they are checked.
PROPOSAL_RULES: tuple[str, ...] = tuple(name for name, _ in (*_ANY_KIND_RULES, *_SPLIT_RULES))


def _rules_for(kind: str) -> tuple[tuple[str, _ProposalRule], ...]:
    """The named rules a proposal of this kind must meet."""
    return (*_ANY_KIND_RULES, *_SPLIT_RULES) if kind == "split" else _ANY_KIND_RULES


def validate_proposal(  # noqa: PLR0913 - the BOARD-R29 inputs; keyword-only callers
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

    Each rule is its own small function, named in :data:`PROPOSAL_RULES`;
    every fault in the message carries the name of the rule it broke, and
    the raised error lists the failed rule names in ``rules``.
    """
    check = _Check(
        issue=issue,
        total_criteria=total_criteria,
        target_rules=tuple(target_rules),
        min_parts=min_parts,
        max_parts=max_parts,
    )
    errors: list[str] = []
    failed: list[str] = []
    for name, rule in _rules_for(proposal.kind):
        faults = rule(proposal, check)
        if faults:
            failed.append(name)
            errors.extend(f"{fault} [rule: {name}]" for fault in faults)
    if errors:
        msg = "the split proposal does not cover the issue: " + "; ".join(errors)
        raise SplitError(msg, rules=tuple(failed))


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
