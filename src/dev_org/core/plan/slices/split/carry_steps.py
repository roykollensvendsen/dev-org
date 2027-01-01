"""The named steps of carrying out a split proposal (BOARD-R30, BOARD-R31).

:func:`dev_org.core.plan.slices.split.carry_out_split` reads as a short list of these
steps: read the proposal, check it, check that no delivery is in flight,
find each new part's files, create the parts, rewrite the parent, record
the answer and move the labels. Each step runs inside :func:`step`, so a
failure names the step that stopped it (issue #2218).

This module knows only the board contract the caller passes in; it never
chooses a concrete adapter (ADR-DEV-012).
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.plan.groom.decisions_carried import carried_decisions, read_epic
from dev_org.core.plan.slices.split.proposal import (
    ANSWERED_MARKER,
    SplitError,
    labels_for_new_slice,
    newest_proposal,
    validate_proposal,
)
from dev_org.core.plan.slices.split.render import (
    AnsweredFields,
    SliceBodyFields,
    render_answered_comment,
    render_slice_body,
)
from dev_org.core.plan.slices.split.rewrite import rewrite_after_split
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.model.slices.slice_parser import Criterion, parse_slice

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from datetime import datetime

    from dev_org.core.plan.slices.split.carry_out import SplitBoard
    from dev_org.core.plan.slices.split.proposal import SplitPart, SplitProposal
    from dev_org.model.slices.slice_parser import SliceForm

_SPLIT_SLICE = re.compile(r"<!-- devorg:split-slice (\d+) part (\d+) -->")


@contextlib.contextmanager
def step(name: str) -> Iterator[None]:
    """Run one named step; a failure inside it names the step.

    A :class:`SplitError` is raised again with the step's name in front of
    its message and in ``step``; any other error keeps its type and gains a
    note naming the step.
    """
    try:
        yield
    except SplitError as error:
        if error.step is not None:
            raise
        msg = f"{name}: {error}"
        raise SplitError(msg, step=name, rules=error.rules) from error
    except Exception as error:
        error.add_note(f"while carrying out a split, in the step: {name}")
        raise


# -- what the steps hand on --------------------------------------------------


@dataclass(frozen=True)
class Parent:
    """The issue being split, as the board shows it before anything changes."""

    issue: int
    title: str
    body: str
    labels: tuple[str, ...]
    milestone: str | None
    form: SliceForm


@dataclass(frozen=True)
class Found:
    """The newest proposal of the parent, and what an earlier run made of it."""

    parent: Parent
    proposal: SplitProposal
    answered: bool
    existing: dict[int, int]

    @property
    def created_known(self) -> dict[int, int]:
        """The parts of this proposal an earlier run already created."""
        numbers = {part.part for part in self.proposal.parts}
        return {part: issue for part, issue in self.existing.items() if part in numbers}

    @property
    def kept_part(self) -> int | None:
        """The number of the part that keeps the parent, or None."""
        return next((p.part for p in self.proposal.parts if p.issue == self.parent.issue), None)

    @property
    def umbrella(self) -> bool:
        """Whether the parent becomes an umbrella no part keeps."""
        return self.proposal.kind == "split" and self.kept_part is None

    @property
    def new_parts(self) -> tuple[SplitPart, ...]:
        """The parts that become new slices."""
        return tuple(part for part in self.proposal.parts if part.issue != self.parent.issue)


@dataclass(frozen=True)
class Checked:
    """A proposal that passed every check, with the criteria texts it moves."""

    texts: dict[int, str]
    total: int


@dataclass(frozen=True)
class OpenDelivery:
    """The parent's pull request a split may touch, if any."""

    number: int | None = None
    labels: tuple[str, ...] = ()


# -- small readers -------------------------------------------------------------


def labels_of(raw: object) -> tuple[str, ...]:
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


def _read_parent(board: SplitBoard, issue: int) -> Parent:
    """The parent issue's title, body, labels, milestone and parsed form."""
    old = board.read_issue(str(issue))
    body = str(old.get("body") or "")
    milestone = old.get("milestone")
    return Parent(
        issue=issue,
        title=str(old.get("title") or ""),
        body=body,
        labels=labels_of(old.get("labels")),
        milestone=milestone if isinstance(milestone, str) and milestone else None,
        form=parse_slice(body),
    )


# -- the steps -----------------------------------------------------------------


def read_proposal(board: SplitBoard, issue: int) -> Found:
    """Step: read the parent and its newest proposal, and what was made of it."""
    parent = _read_parent(board, issue)
    comments = board.issue_comments(str(issue))
    newest = newest_proposal(comments)
    if newest is None:
        msg = f"no split is proposed for #{issue}; split it by hand"
        raise SplitError(msg)
    proposal, index = newest
    answered = any(ANSWERED_MARKER in comment for comment in comments[index + 1 :])
    return Found(parent=parent, proposal=proposal, answered=answered, existing=_existing_slices(board, issue))


def _texts_from_made_slice(
    board: SplitBoard, issue: int, part: SplitPart, number: int, texts: dict[int, str]
) -> None:
    """Add the criteria texts a slice an earlier run made carries, checking they agree."""
    made = parse_slice(str(board.read_issue(str(number)).get("body") or ""))
    for criteria_number, made_criterion in zip(part.criteria, made.criteria, strict=False):
        if criteria_number in texts and texts[criteria_number] != made_criterion.text:
            msg = f"criterion {criteria_number} reads two ways on #{issue} and #{number}"
            raise SplitError(msg)
        texts.setdefault(criteria_number, made_criterion.text)


def _criteria_texts(board: SplitBoard, found: Found) -> dict[int, str]:
    """Criterion texts by number, from the parent and any slice already made.

    On a resume after the old body was already rewritten, the moved
    criteria texts live only in the slices an earlier run created; reading
    them back (in part order) restores the word-for-word text without ever
    guessing it.
    """
    texts = {criterion.n: criterion.text for criterion in found.parent.form.criteria}
    for part in found.proposal.parts:
        number = found.existing.get(part.part)
        if number is not None:
            _texts_from_made_slice(board, found.parent.issue, part, number, texts)
    return texts


def check_proposal(board: SplitBoard, found: Found) -> Checked:
    """Step: every moved criterion reads word for word, and the proposal meets every rule."""
    proposal = found.proposal
    texts = _criteria_texts(board, found)
    placed = [n for part in proposal.parts for n in part.criteria]
    total = max([len(found.parent.form.criteria), *placed, 0])
    missing = [number for number in placed if number not in texts]
    if missing:
        msg = f"criterion {missing[0]} of #{found.parent.issue} cannot be read word for word"
        raise SplitError(msg)
    rules = proposal.target_rules or tuple(rule for part in proposal.parts for rule in part.rules)
    validate_proposal(proposal, issue=found.parent.issue, total_criteria=total, target_rules=rules)
    return Checked(texts=texts, total=total)


def check_no_delivery_in_flight(board: SplitBoard, found: Found) -> OpenDelivery:
    """Step: refuse while a delivery runs; a draft waiting for this split is fine."""
    issue = found.parent.issue
    row = board.open_pr_for_issue(str(issue))
    if row is None:
        return OpenDelivery(number=found.proposal.pr)
    text = str(row.get("number") or "")
    labels = labels_of(row.get("labels"))
    if not (bool(row.get("draft")) and NEEDS_SPLIT_LABEL in labels):
        msg = (
            f"a delivery of #{issue} is in flight (pull request #{text}); "
            "a split never runs while a delivery is in flight"
        )
        raise SplitError(msg)
    number = int(text) if text.isdigit() else found.proposal.pr
    return OpenDelivery(number=number, labels=labels)


def files_of_new_parts(found: Found) -> dict[int, tuple[str, ...]]:
    """Step: every new part has files, found before anything is created.

    A part names its own expected files or takes the parent's, so a run
    never starts and stops on a part it cannot make.
    """
    files_by_part: dict[int, tuple[str, ...]] = {}
    for part in found.new_parts:
        files = part.expected_files or found.parent.form.expected_files
        if not files:
            msg = f"part {part.part} names no expected files, and #{found.parent.issue} lists none to copy"
            raise SplitError(msg)
        files_by_part[part.part] = files
    return files_by_part


@dataclass(frozen=True)
class CreateInput:
    """What creating the new parts reads besides the board."""

    found: Found
    checked: Checked
    files_by_part: Mapping[int, tuple[str, ...]]
    now: datetime


def _known_titles(board: SplitBoard, found: Found, created: Mapping[int, int]) -> dict[int, str]:
    """Titles by part and by issue number, for naming what a part depends on."""
    titles: dict[int, str] = {found.parent.issue: found.parent.title}
    titles.update({part.part: part.title for part in found.proposal.parts if part.title})
    for part in found.proposal.parts:
        if part.part in created and part.title is None:
            titles[created[part.part]] = str(board.read_issue(str(created[part.part])).get("title") or "")
    return titles


def create_parts(board: SplitBoard, given: CreateInput) -> dict[int, int]:
    """Step: create each new slice not created yet; return issue numbers by part.

    Each slice is created in the parent's milestone, the operator's iteration: copying
    it here is the only milestone write dev-org makes (BOARD-R37). The proof is
    ``src/dev_org/adapters/gateway/github/tests/test_milestone_left_alone.py``.
    """
    found = given.found
    created = dict(found.created_known)
    titles = _known_titles(board, found, created)
    decisions = carried_decisions(found.parent.body, read_epic(board.read_issue, found.parent.form.epic))
    for part in found.new_parts:
        if part.part in created:
            continue
        body = render_slice_body(
            SliceBodyFields(
                issue=found.parent.issue,
                total_criteria=given.checked.total,
                epic=found.parent.form.epic,
                part=part,
                criteria_texts=given.checked.texts,
                depends_on=_resolved_depends(part, created, titles, board),
                expected_files=given.files_by_part[part.part],
                when=given.now,
                decisions=decisions,
            )
        )
        number = int(
            board.create_issue(
                title=part.title or "",
                body=body,
                labels=labels_for_new_slice(found.parent.labels),
                milestone=found.parent.milestone,
            )
        )
        created[part.part] = number
        titles[number] = part.title or ""
    return created


def _kept_criteria(found: Found, texts: Mapping[int, str]) -> tuple[Criterion, ...]:
    """The criteria the part that keeps the parent holds, ticks kept."""
    kept = next((p for p in found.proposal.parts if p.part == found.kept_part), None)
    if kept is None:
        return ()
    ticked = {criterion.n: criterion.ticked for criterion in found.parent.form.criteria}
    return tuple(Criterion(n=n, ticked=ticked.get(n, False), text=texts[n]) for n in kept.criteria)


def rewrite_parent(board: SplitBoard, found: Found, checked: Checked, created: Mapping[int, int]) -> None:
    """Step: rewrite the parent's criteria with a line naming what moved."""
    moved = tuple((part.criteria, created[part.part]) for part in found.new_parts)
    split_into = (
        tuple((created[part.part], part.title or "") for part in found.new_parts) if found.umbrella else None
    )
    old_body = found.parent.body
    new_body = rewrite_after_split(
        old_body, kept=_kept_criteria(found, checked.texts), moved=moved, split_into=split_into
    )
    if new_body != old_body:
        board.update_issue(str(found.parent.issue), {"body": new_body})


def record_answer(
    board: SplitBoard, found: Found, created: Mapping[int, int], pr: int | None, now: datetime
) -> None:
    """Step: write the ``answered`` comment that marks the proposal carried out."""
    issue = found.parent.issue
    kept = found.kept_part if found.proposal.kind == "split" else None
    comment = render_answered_comment(
        AnsweredFields(
            issue=issue, proposal=found.proposal, created=dict(created), kept_part=kept, pr=pr, when=now
        )
    )
    board.add_issue_comment(str(issue), comment)


def move_labels(board: SplitBoard, found: Found, delivery: OpenDelivery) -> None:
    """Step: take ``needs:split`` off the parent and its pull request.

    An umbrella no part keeps also loses ``ready``.
    """
    remove = (NEEDS_SPLIT_LABEL, READY_LABEL) if found.umbrella else (NEEDS_SPLIT_LABEL,)
    _remove_labels(board, str(found.parent.issue), found.parent.labels, remove)
    if delivery.number is not None:
        _remove_labels(board, str(delivery.number), delivery.labels, (NEEDS_SPLIT_LABEL,))


def mark_delivery_ready(board: SplitBoard, delivery: OpenDelivery) -> None:
    """Step of a ``finish`` proposal: take the waiting draft out of draft."""
    if delivery.number is not None:
        board.mark_pr_ready(str(delivery.number))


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
