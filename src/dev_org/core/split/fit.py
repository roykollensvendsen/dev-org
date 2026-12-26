"""Fit an engine's split proposal to the rule ``dev-org approve`` applies (issue #2097).

An engine tends to give every criterion its own part, and ``approve``
refuses any part that keeps fewer than two criteria. Before a proposal is
posted, :func:`join_thin_parts` joins each such part with a neighbour, and
:func:`check_fits` runs the very check ``approve`` runs
(:func:`~dev_org.core.split.proposal.validate_proposal`), so a proposal that
can never be carried out is refused instead of posted. This is policy over
the proposal alone: it knows nothing of the engine that wrote it.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.core.backlog_groom import (
    GroomRefusedError,
    IssueKeptWholeError,
    SplitProposalRefusedError,
    split_limit_faults,
    title_faults,
)
from dev_org.core.slice_parser import parse_body, parse_slice
from dev_org.core.split.proposal import (
    MAX_CRITERIA,
    MIN_CRITERIA,
    SplitError,
    is_one_whole_part,
    proposal_from_dict,
    validate_proposal,
)
from dev_org.core.wiring_place import wiring_faults

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_org.core.split.proposal import SplitPart, SplitProposal


def _merged(first: SplitPart, second: SplitPart) -> SplitPart:
    """One part holding both parts' criteria, files and dependencies; ``first`` names it."""
    return replace(
        first,
        criteria=tuple(sorted({*first.criteria, *second.criteria})),
        depends_on=tuple(dict.fromkeys((*first.depends_on, *second.depends_on))),
        depends_on_parts=tuple(dict.fromkeys((*first.depends_on_parts, *second.depends_on_parts))),
        expected_files=tuple(dict.fromkeys((*first.expected_files, *second.expected_files))),
        rules=tuple(dict.fromkeys((*first.rules, *second.rules))),
    )


def _neighbour(parts: list[SplitPart], index: int) -> int:
    """The index of the neighbour a thin part joins: the one that keeps it at 3 or fewer."""
    size = len(parts[index].criteria)
    candidates = [i for i in (index - 1, index + 1) if 0 <= i < len(parts)]
    fitting = [i for i in candidates if size + len(parts[i].criteria) <= MAX_CRITERIA]
    return (fitting or candidates)[0]


def _renumbered(parts: list[SplitPart], joined: dict[int, int]) -> tuple[SplitPart, ...]:
    """Number the parts 1..N again, pointing every dependency at the part it now lies in."""
    new_number = {part.part: position for position, part in enumerate(parts, start=1)}
    for old, into in joined.items():
        new_number[old] = new_number[into]
    result = []
    for part in parts:
        number = new_number[part.part]
        depends = tuple(dict.fromkeys(new_number.get(d, d) for d in part.depends_on_parts))
        result.append(replace(part, part=number, depends_on_parts=tuple(d for d in depends if d != number)))
    return tuple(result)


def join_thin_parts(proposal: SplitProposal) -> SplitProposal:
    """The proposal with every part of fewer than two criteria joined with a neighbour.

    A thin part joins the part before it, or the one after it when that keeps
    the joined part at three criteria or fewer; the earlier part's title
    stays. Parts are numbered 1..N again afterwards.
    """
    parts = list(proposal.parts)
    joined: dict[int, int] = {}
    while len(parts) > 1:
        thin = next((i for i, part in enumerate(parts) if len(part.criteria) < MIN_CRITERIA), None)
        if thin is None:
            break
        other = _neighbour(parts, thin)
        low, high = sorted((thin, other))
        joined[parts[high].part] = parts[low].part
        for old, into in joined.items():
            if into == parts[high].part:
                joined[old] = parts[low].part
        parts[low : high + 1] = [_merged(parts[low], parts[high])]
    return replace(proposal, parts=_renumbered(parts, joined))


def check_one_part(proposal: SplitProposal, *, body: str) -> None:
    """Decide an answer of one part that takes every criterion; return quietly for any other answer.

    The issue then passes the issue check and breaks no size limit, and
    stays whole (:class:`IssueKeptWholeError`), or it breaks one, and the
    refusal names each limit and its count (issue #4495).
    """
    form = parse_body(body)
    if not is_one_whole_part(proposal, total_criteria=len(form.criteria)):
        return
    faults = [fault.words for fault in form.faults] + split_limit_faults(body)
    if not faults:
        raise IssueKeptWholeError
    reasons = [f"one part is not enough, for the issue breaks a limit: {fault}" for fault in faults]
    raise SplitProposalRefusedError(reasons)


def check_fits(proposal: SplitProposal, *, issue: int, body: str) -> None:
    """Raise :class:`SplitProposalRefusedError` when ``dev-org approve`` would refuse the proposal.

    One part that takes every criterion is decided first (:func:`check_one_part`).
    """
    check_one_part(proposal, body=body)
    total = len(parse_slice(body).criteria)
    try:
        validate_proposal(proposal, issue=issue, total_criteria=total)
    except SplitError as error:
        raise SplitProposalRefusedError([str(error)]) from error


def _part_faults(part: SplitPart) -> list[str]:
    """Why the grooming rules refuse one part: its title, or new wiring under the commands folder."""
    return [*title_faults(part.title or ""), *wiring_faults(part.expected_files).values()]


def fit_engine_split(
    data: Mapping[str, object], *, issue: int | None = None, body: str = ""
) -> SplitProposal:
    """An engine's proposal, its thin parts joined and, given ``issue``, checked as approve checks it.

    A proposal without parts is a ValueError, a part with a title or
    a file the grooming rules refuse a :class:`GroomRefusedError`, and one ``approve``
    would still refuse a :class:`SplitProposalRefusedError`.
    """
    proposal = proposal_from_dict({**data, "kind": "split"})
    if not proposal.parts:
        msg = "the engine's split proposal has no parts"
        raise ValueError(msg)
    faults = [f"part {part.part}: {fault}" for part in proposal.parts for fault in _part_faults(part)]
    if faults:
        raise GroomRefusedError(faults)
    proposal = join_thin_parts(proposal)
    if issue is not None:
        check_fits(proposal, issue=issue, body=body)
    return proposal
