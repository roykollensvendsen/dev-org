"""Backlog refill: keep a stock of free ready issues for the delivery lanes.

Issue #1520: lanes stood free because few ready issues were takeable. The
rule is just-in-time breakdown with a buffer. When the free ready issues
number fewer than twice the lanes, the next slices from the open epics are
filed, in priority order, skipping any slice whose expected files collide
with work in flight, an open pull request, or another free ready issue.
Among slices of equal priority, the one touching the most-contended file
comes first, because splitting it frees the most later work.

The core only decides *which* slices to file. Where candidates come from
and how an issue is created are the caller's callables (ADR-DEV-012).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace

from dev_org.model.backlog.decision_hold import epic_body, hold_reason
from dev_org.model.backlog.refill_titles import title_repeat
from dev_org.model.board.board import BoardIssue, eligible, slice_reasons
from dev_org.model.board.board_files import expected_files, lane_files
from dev_org.model.names.labels import TYPE_DELIVERY_LABEL
from dev_org.model.slices.slice_parser import CRITERIA_MAX, FILES_MAX, TITLE_MAX, parse_body

#: How many free ready issues the stock holds per lane.
STOCK_PER_LANE = 2
READY_LABEL = "ready"
REFILL_EVENT = "backlog.refilled"

Emit = Callable[[str, dict[str, object]], None]
FileIssue = Callable[["Candidate"], str]
#: The issue a ``## Depends on`` number stands for: itself for an issue, the
#: issue a pull request closes, or None for a pull request that closes none.
IssueFor = Callable[[int], "int | None"]
#: Hands a failing draft and the ready-check's fault text back to the drafting session.
Redraft = Callable[["Candidate", str], "Candidate | None"]
#: The files already spoken for, each set with the words for who holds it, in the order they are asked.
_Claims = Sequence[tuple[AbstractSet[str], str]]

_DEPENDS_SECTION = re.compile(r"^## Depends on[ \t]*\n.*?(?=^## |\Z)", re.MULTILINE | re.DOTALL)


@dataclass(frozen=True)
class Candidate:
    """One slice an open epic could be broken into next."""

    epic: str
    title: str
    body: str
    priority: int = 3

    @property
    def labels(self) -> frozenset[str]:
        """The labels the slice is filed with: a delivery, its priority, and ``ready``."""
        return frozenset({TYPE_DELIVERY_LABEL, f"prio:{self.priority}", READY_LABEL})

    def as_issue(self) -> BoardIssue:
        """The slice as the board would hold it once filed, for the ready-check verdict."""
        return BoardIssue("new", self.title, labels=self.labels, body=self.body)

    @property
    def files(self) -> frozenset[str]:
        """The files the slice's ``## Expected files`` list names."""
        return expected_files(self.body)


@dataclass(frozen=True)
class RefillPlan:
    """What one refill decided: the slices to file and the ones passed over."""

    target: int
    free: int
    chosen: tuple[Candidate, ...] = ()
    passed_over: tuple[tuple[Candidate, str], ...] = field(default=())
    #: Each draft sent back once, with the ready-check fault its first draft had.
    redrafted: tuple[tuple[Candidate, str], ...] = field(default=())
    #: The titles of the chosen slices that are cleanups from the quality hotspot list (issue #2343).
    from_hotspots: tuple[str, ...] = ()
    #: Each source asked, in order, as ``(name, drafted, why none)`` (issue #3497).
    sources: tuple[tuple[str, int, str], ...] = ()


def source_note(name: str, plan: RefillPlan, offered: int) -> tuple[str, int, str]:
    """How many slices one source gave the plan, and why it gave none when it gave none."""
    if plan.chosen:
        return (name, len(plan.chosen), "")
    if plan.free >= plan.target:
        return (name, 0, "the free ready stock already meets the target")
    if not offered:
        return (name, 0, "it offered no draft")
    return (name, 0, f"all {offered} drafts were passed over")


def _with_depends(body: str, numbers: Sequence[int]) -> str:
    listed = "\n".join(f"- #{n}" for n in numbers) or "- nothing"
    section = f"## Depends on\n\n{listed}\n"
    if _DEPENDS_SECTION.search(body):
        return _DEPENDS_SECTION.sub(lambda _: section + "\n", body, count=1).rstrip() + "\n"
    return f"{body.rstrip()}\n\n{section}"


#: Why a draft is not filed when it names no requirement the brief offered (issue #6842).
NO_SOURCE = "it names no requirement id the brief offered"

_SOURCE_SECTION = re.compile(r"^## Source[ \t]*\n.*?(?=^## |\Z)", re.MULTILINE | re.DOTALL)
_AFTER_WHY = re.compile(r"^## Why[ \t]*\n.*?(?=^## )", re.MULTILINE | re.DOTALL)


def names_id(text: str, rule: str) -> bool:
    """Whether the text names the rule id as a whole word: ``R1`` is not in ``R12`` or ``DEL-R1``."""
    return re.search(rf"(?<![A-Za-z0-9-]){re.escape(rule)}(?![A-Za-z0-9])", text) is not None


def with_source(candidate: Candidate, offered: Sequence[str]) -> Candidate | None:
    """The draft with a ``## Source`` section listing the offered ids it names, or None when it names none.

    BOARD-R44 asks an issue to name by id the rules it moves. Only an id the
    brief offered is listed, one per line, so a guessed id never reaches the
    board; a ``## Source`` section the draft wrote itself is replaced.
    """
    text = _SOURCE_SECTION.sub("", f"{candidate.title}\n{candidate.body}")
    named = [rule for rule in offered if names_id(text, rule)]
    if not named:
        return None
    section = "## Source\n\n" + "".join(f"- {rule}\n" for rule in named) + "\n"
    return replace(candidate, body=_after_why(_SOURCE_SECTION.sub("", candidate.body), section))


def _after_why(body: str, section: str) -> str:
    """The body with the section placed right after ``## Why``, or at its end when it has none."""
    why = _AFTER_WHY.search(body)
    if why is None:
        return f"{body.rstrip()}\n\n{section.rstrip()}\n"
    return (body[: why.end()] + section + body[why.end() :]).rstrip() + "\n"


def _mapped(numbers: Sequence[int], strays: Sequence[int], issue_for: IssueFor) -> list[int]:
    found = {n: issue_for(n) for n in strays}
    mapped = [found.get(n, n) for n in numbers]
    return list(dict.fromkeys(n for n in mapped if n is not None))


def mend_depends(
    candidate: Candidate, issues: Iterable[BoardIssue], issue_for: IssueFor | None = None
) -> Candidate:
    """The draft with its ``## Depends on`` list mended before the ready-check judges it.

    Issue #2291: on 21 December every draft failed on this list and none was
    filed. A missing or garbled list is rewritten (``- nothing`` when it names
    no number), and a number that is a pull request becomes the issue it
    closes, or is dropped when it closes none. ``issue_for`` is the caller's
    board read; without it only the list's form is mended.
    """
    parsed = parse_body(candidate.body)
    malformed = any(fault.code == "no_depends" for fault in parsed.faults)
    known = {issue.external_id.removeprefix("GH-") for issue in issues}
    strays = [n for n in parsed.depends_on if str(n) not in known] if issue_for else []
    numbers = _mapped(parsed.depends_on, strays, issue_for) if issue_for else list(parsed.depends_on)
    if not malformed and numbers == list(parsed.depends_on):
        return candidate
    return replace(candidate, body=_with_depends(candidate.body, numbers))


@dataclass(frozen=True)
class DraftMend:
    """The caller's means to mend a failing draft: the board read and the drafting session."""

    issue_for: IssueFor | None = None
    redraft: Redraft | None = None
    #: Every open issue, also those being delivered, which the loop's list to pick from leaves out.
    open_issues: tuple[BoardIssue, ...] = ()
    #: Each decision record by name with its status word; a draft naming one not accepted waits (issue #3493).
    decisions: tuple[tuple[str, str], ...] = ()

    def waits_on(self, candidate: Candidate, issues: Sequence[BoardIssue]) -> str | None:
        """Why the draft waits for the owner to accept a decision record, or None."""
        texts = (candidate.body, epic_body(candidate.epic, (*self.open_issues, *issues)))
        return hold_reason(texts, dict(self.decisions))

    def covering(self, candidate: Candidate, issues: Sequence[BoardIssue]) -> str | None:
        """Why an open issue already holds the draft, by its files or its title, or None.

        The open issues are looked for in ``issues`` when no whole board was given.
        """
        board = self.open_issues or issues
        by_files = covering_issue(candidate, board)
        if by_files:
            return f"open issue #{by_files} already covers its files"
        by_title = title_repeat(candidate.epic, candidate.title, board)
        return f"open issue #{by_title} already says this" if by_title else None

    def judge(self, candidate: Candidate, issues: Sequence[BoardIssue]) -> tuple[Candidate, list[str], str]:
        """The draft to judge, its ready-check reasons, and the first draft's fault when sent back.

        A draft still failing after the mend goes back to the drafting
        session once with the check's own fault text; the second draft is
        mended and judged the same way, and never sent back again.
        """
        mended = mend_depends(candidate, issues, self.issue_for)
        unready = slice_reasons(mended.as_issue(), issues)
        if not unready or self.redraft is None:
            return mended, unready, ""
        fault = "; ".join(unready)
        second = self.redraft(mended, fault)
        if second is None:
            return mended, unready, fault
        second = mend_depends(second, issues, self.issue_for)
        return second, slice_reasons(second.as_issue(), issues), fault


def triage_holds(candidate: Candidate) -> str | None:
    """Why the triage would hold the drafted slice once filed, or None when it would not.

    Issue #1557: the first refilled issue carried four criteria and was held
    with ``needs:split``, because ready-check does not count criteria while
    the triage does (BOARD-R5). The refill now applies the triage's own counts.
    """
    parsed = parse_body(candidate.body)
    if len(parsed.criteria) > CRITERIA_MAX:
        return f"{len(parsed.criteria)} criteria, at most {CRITERIA_MAX}"
    if len(candidate.title) > TITLE_MAX:
        return f"a title of {len(candidate.title)} characters, at most {TITLE_MAX}"
    if len(parsed.expected_files) > FILES_MAX:
        return f"{len(parsed.expected_files)} expected files, at most {FILES_MAX}"
    if any(fault.code == "no_depends" for fault in parsed.faults):
        return "no Depends on list"
    return None


def free_ready(issues: Iterable[BoardIssue], in_flight_files: Iterable[str]) -> list[BoardIssue]:
    """The issues the loop's select could pick now: eligible, and clear of work in flight.

    Issue #1544: the refill once counted 3 free issues while the select found
    none, because it kept its own looser test. It now asks the select's own
    gate (``eligible``) and its own overlap rule (``lane_files``).
    """
    busy = frozenset(in_flight_files)
    return [issue for issue in issues if eligible(issue) is None and not (lane_files(issue) & busy)]


def contention(issues: Iterable[BoardIssue], pr_files: Iterable[Iterable[str]] = ()) -> Counter[str]:
    """How many open issues and open pull requests name each file."""
    counts: Counter[str] = Counter()
    for issue in issues:
        counts.update(expected_files(issue.body))
    for files in pr_files:
        counts.update(frozenset(files))
    return counts


def _order(candidates: Sequence[Candidate], counts: Counter[str]) -> list[Candidate]:
    def key(pair: tuple[int, Candidate]) -> tuple[int, int, int]:
        index, candidate = pair
        hottest = max((counts[name] for name in candidate.files), default=0)
        return (candidate.priority, -hottest, index)

    return [candidate for _, candidate in sorted(enumerate(candidates), key=key)]


def plan_refill(
    issues: Sequence[BoardIssue],
    candidates: Sequence[Candidate],
    *,
    lanes: int,
    in_flight_files: Iterable[str] = (),
    pr_files: Sequence[Iterable[str]] = (),
) -> RefillPlan:
    """Choose the slices that bring the free ready stock up to twice the lanes.

    Only the list's form is mended here; :func:`plan_mended` also takes the
    caller's board read and drafting session.
    """
    return _plan(issues, candidates, lanes, (frozenset(in_flight_files), pr_files), DraftMend())


def plan_mended(
    issues: Sequence[BoardIssue],
    candidates: Sequence[Candidate],
    *,
    lanes: int,
    in_flight_files: Iterable[str] = (),
    mend: DraftMend,
) -> RefillPlan:
    """:func:`plan_refill`, with each draft mended and sent back once if it still fails (issue #2291)."""
    return _plan(issues, candidates, lanes, (frozenset(in_flight_files), ()), mend)


def _plan(
    issues: Sequence[BoardIssue],
    candidates: Sequence[Candidate],
    lanes: int,
    overlaps: tuple[frozenset[str], Sequence[Iterable[str]]],
    mend: DraftMend,
) -> RefillPlan:
    busy, pr_files = overlaps
    free = free_ready(issues, busy)
    target = STOCK_PER_LANE * lanes
    if len(free) >= target:
        return RefillPlan(target=target, free=len(free))
    prs = frozenset().union(*(frozenset(files) for files in pr_files))
    taken: set[str] = set().union(*(expected_files(issue.body) for issue in free))
    # ``taken`` grows with each chosen slice, so a later draft on the same files is passed over.
    claims: _Claims = (
        (busy, "a delivery in flight"),
        (prs, "an open pull request"),
        (taken, "another free ready issue"),
    )
    chosen: list[Candidate] = []
    passed: list[tuple[Candidate, str]] = []
    redrafted: list[tuple[Candidate, str]] = []
    for draft in _order(candidates, contention(issues, pr_files)):
        if len(free) + len(chosen) >= target:
            break
        candidate, unready, first = mend.judge(draft, issues)
        if first:
            redrafted.append((candidate, first))
        why = (
            _unready_words(first, unready)
            if unready
            else mend.waits_on(candidate, issues)
            or _blocked(candidate, claims, mend.covering(candidate, issues))
        )
        if why:
            passed.append((candidate, why))
        else:
            chosen.append(candidate)
            taken |= candidate.files
    return RefillPlan(
        target=target,
        free=len(free),
        chosen=tuple(chosen),
        passed_over=tuple(passed),
        redrafted=tuple(redrafted),
    )


def _is_test(path: str) -> bool:
    """Whether a path is a test file; the merge step's own rule sits in a layer this module may not read."""
    name = path.rsplit("/", 1)[-1]
    return path.startswith("tests/") or (name.startswith("test_") and name.endswith(".py"))


def _plain(files: Iterable[str]) -> frozenset[str]:
    """The file names without the backticks some issues put around them."""
    return frozenset(name.strip("`") for name in files)


def _repeats(draft: frozenset[str], named: frozenset[str]) -> bool:
    """Whether an issue naming the files ``named`` already covers a draft naming ``draft``.

    It does when it names every source file of the draft. A shared test file
    alone is no repeat, unless the draft has no source file and the two lists
    are the same, as when issue #2989 repeated issue #2985.
    """
    sources = frozenset(path for path in draft if not _is_test(path))
    return sources <= named if sources else draft == named


def covering_issue(candidate: Candidate, issues: Iterable[BoardIssue]) -> str | None:
    """The number of the open delivery issue the draft repeats, or None (issue #3001)."""
    files = _plain(candidate.files)
    for issue in issues:
        if TYPE_DELIVERY_LABEL in issue.labels and _repeats(files, _plain(expected_files(issue.body))):
            return issue.external_id.removeprefix("GH-")
    return None


def _blocked(candidate: Candidate, claims: _Claims, covering: str | None) -> str | None:
    """Why a draft that passed the ready-check is still not filed, or None; the first reason wins."""
    held = triage_holds(candidate)
    if held:
        return f"the triage would hold it: {held}"
    if covering:
        return covering
    return next((f"its files overlap {holder}" for files, holder in claims if candidate.files & files), None)


def _unready_words(first: str, unready: Sequence[str]) -> str:
    if not first:
        return f"it fails ready-check: {unready[0]}"
    return f"it fails ready-check: {first}; sent back once, it still fails: {'; '.join(unready)}"


def refill(
    plan: RefillPlan, file_issue: FileIssue, emit: Emit, *, already_done: Sequence[Candidate] = ()
) -> list[str]:
    """File a plan's slices and write one ``backlog.refilled`` event; return the new numbers.

    ``file_issue`` creates the slice as a ``ready`` issue; the caller checks
    it with ``dev-org ready-check`` before labelling it. ``already_done``
    names the slices the source dropped because main already holds their
    target (issue #1531).
    """
    if not plan.chosen and not plan.passed_over and not already_done and not plan.redrafted:
        return []
    filed = [file_issue(candidate) for candidate in plan.chosen]
    emit(
        REFILL_EVENT,
        {
            "target": plan.target,
            "free": plan.free,
            "filed": [
                {"external_id": number, "epic": c.epic, "title": c.title}
                for number, c in zip(filed, plan.chosen, strict=True)
            ],
            "passed_over": [{"epic": c.epic, "title": c.title, "why": why} for c, why in plan.passed_over],
            "already_done": [{"epic": c.epic, "title": c.title} for c in already_done],
            "redrafted": [{"epic": c.epic, "title": c.title, "fault": fault} for c, fault in plan.redrafted],
            "from_hotspots": list(plan.from_hotspots),
            "sources": _sources(plan),
        },
    )
    return filed


def _sources(plan: RefillPlan) -> list[dict[str, object]]:
    """Each source the plan asked, with how many slices it drafted and why it gave none."""
    return [{"source": name, "drafted": n, "why": why} for name, n, why in plan.sources]
