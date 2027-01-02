"""The idle lane's refill: an engine drafts the next slices of the open epics (issue #1531).

The core's :mod:`dev_org.model.backlog.backlog_refill` decides *which* candidate
slices to file so the free ready stock reaches twice the lanes; it leaves
where candidates come from and how an issue is filed to its caller
(ADR-DEV-012). This adapter is both:

- :class:`RefillSource` asks an engine to read the open epics and the
  module map and draft the next slices as issue bodies. A slice whose
  expected new folder or file already exists on main is dropped as
  already done. When all it drafted is done, it asks once more for the
  next parts beyond the epics' lists (issue #1544).
- :class:`RefillStep` is the loop's idle step: it counts the free ready
  issues and, only when they number fewer than the target, asks the
  source, runs ``plan_refill``, and files the chosen slices.
"""

from __future__ import annotations

import json
import pathlib
import re
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.adapters.agents.groom.refill_requirements import named_requirements_section
from dev_org.foundation.support.git_run import GitTimeoutError, run_git
from dev_org.model.backlog.backlog_refill import (
    NO_SOURCE,
    REFILL_EVENT,
    STOCK_PER_LANE,
    Candidate,
    DraftMend,
    free_ready,
    names_id,
    plan_mended,
    refill,
    source_note,
    with_source,
)
from dev_org.model.backlog.refill_hotspots import (
    EPIC_SOURCE,
    HOTSPOT_TOP,
    Hotspot,
    hotspot_lines,
    with_cleanups,
)
from dev_org.model.backlog.refill_spec import requirement_paragraphs, requirements_section
from dev_org.model.names.labels import TYPE_EPIC_LABEL
from dev_org.model.slices.slice_parser import CRITERIA_MAX, EPIC_LINE, FILES_MAX, TITLE_MAX

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.model.backlog.backlog_refill import Emit, FileIssue
    from dev_org.model.board.board import BoardIssue

#: The pause after a draft that filed nothing, so an empty answer is not asked again each look.
REFILL_EVERY_S = 1800

#: The pause after a draft that filed issues, once the free ready stock is below the lanes (issue #2415).
REFILL_AFTER_FILING_S = 300

#: The triage's limits on a slice (BOARD-R5), stated in the brief so a draft meets them (issue #1557).
TRIAGE_LIMITS = {"title_max": TITLE_MAX, "criteria_max": CRITERIA_MAX, "files_max": FILES_MAX}

_JSON_BLOCK = re.compile(r"```json\n(.*?)```", re.DOTALL)

REFILL_BRIEF = """You keep the backlog of a software project stocked with ready slices.
Read the open epics and the module map below, and draft the next slices that are
not yet on the board. Answer with one ```json block only: a list of objects with
"epic" (the epic's number), "title", "priority" (1-3), "creates" (the new folders
or files the slice adds) and "body", an issue body with the sections "## Why",
"## Acceptance criteria" (numbered "- [ ] 1." items), "## Expected files" and
"## Depends on".

The triage holds a slice that breaks its limits, so keep every slice inside them:
a title of at most {title_max} characters, at most {criteria_max} acceptance criteria,
at most {files_max} expected files, and always a "## Depends on" list (write
"- nothing" when it depends on no issue). Split a larger part into two slices.

Module map:

{module_map}

The top of the quality hotspot list, with each module's functions over
complexity 10. Code quality comes first: when the epics hold too few slices,
the refill files a cleanup for a hotspot no other work touches.

{hotspots}

{requirements}Open epics:

{epics}
"""


BEYOND_BRIEF = """Every slice you drafted is already done on main:

{done}

The epics' own lists are used up. Draft the next parts instead, from each
epic's goal and from the module map's entries that main does not hold yet:

{remaining}

Do not draft a slice whose title or new files are listed above as done.
Answer in the same ```json form as before.

{requirements}Open epics:

{epics}
"""

REDRAFT_BRIEF = """The ready-check refused this slice you drafted for epic #{epic}:

{fault}

Fix exactly that and answer with one ```json block holding a list of one object
in the same form as before ("epic", "title", "priority", "creates", "body").
"## Depends on" names issues only, never a pull request; write "- nothing"
when the slice depends on no issue.

Title: {title}

{body}
"""

_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|\s*(src/[^|\s]+/)\s*\|\s*([^|]*?)\s*\|")


def remaining_modules(module_map: str, exists: Callable[[str], bool | None]) -> list[str]:
    """The module map's proposed folders that main does not hold yet, one line each (issue #1544).

    A folder git could not read in time is left out: unknown is not missing (issue #5499).
    """
    lines = []
    for row in module_map.splitlines():
        match = _ROW.match(row)
        if match and exists(match.group(2)) is False:
            name, folder, why = match.groups()
            lines.append(f"- {name} ({folder}): {why}")
    return lines


#: Drafts kept out of the plan, each with the words for why.
_KeptOut = tuple[tuple[Candidate, str], ...]


@dataclass(frozen=True)
class Drafted:
    """What the source drafted: the slices to consider and those main already holds."""

    candidates: tuple[Candidate, ...] = ()
    already_done: tuple[Candidate, ...] = ()
    #: The top of the hotspot list the brief named, for a cleanup when the epics run dry (issue #2343).
    hotspots: tuple[Hotspot, ...] = ()
    #: The slices kept out because git could not say in time whether main holds them (issue #5499).
    unknown: tuple[tuple[Candidate, str], ...] = ()
    #: The slices kept out because they name no requirement id the brief offered (issue #6842).
    unsourced: _KeptOut = ()


#: Why a slice is kept out when git did not answer in time about the paths it creates.
UNKNOWN_ON_MAIN = "whether main already holds its new files is unknown: git did not answer in time"


def on_main(path: str) -> bool | None:
    """Whether ``origin/main`` holds the file or folder, or None when git did not answer in time.

    Git runs under ``run_git``'s time limit (DEL-R51, issue #5499), so a hung
    git costs one look, never the refill; a path it could not read is unknown,
    never missing.
    """
    try:
        code, _ = run_git(pathlib.Path.cwd(), ["cat-file", "-e", f"origin/main:{path.rstrip('/')}"])
    except GitTimeoutError:
        return None
    except RuntimeError:
        return False
    return code == 0


def _verdict(exists: Callable[[str], bool | None], creates: Sequence[str]) -> bool | None:
    """True when main holds one of the paths, None when one could not be read, else False."""
    unknown = False
    for path in creates:
        seen = exists(path)
        if seen:
            return True
        unknown = unknown or seen is None
    return None if unknown else False


def parse_drafts(answer: str) -> list[tuple[Candidate, tuple[str, ...]]]:
    """The engine's slices with the paths each creates; ValueError or TypeError when unreadable."""
    match = _JSON_BLOCK.search(answer)
    raw = json.loads(match.group(1) if match else answer)
    if not isinstance(raw, list):
        msg = "the refill answer is not a list of slices"
        raise TypeError(msg)
    drafts = []
    for item in raw:
        candidate = Candidate(
            epic=str(item["epic"]),
            title=str(item["title"]),
            body=str(item["body"]),
            priority=int(item.get("priority", 3)),
        )
        drafts.append((candidate, tuple(str(path) for path in item.get("creates", ()))))
    return drafts


def epic_children(issues: Sequence[BoardIssue], epics: Sequence[BoardIssue]) -> list[BoardIssue]:
    """The open issues whose first line says ``Part of epic #N`` for one of the epics (BOARD-R33)."""
    numbers = {epic.external_id for epic in epics}
    children = []
    for issue in issues:
        lines = issue.body.strip().splitlines()
        match = EPIC_LINE.match(lines[0].strip()) if lines else None
        if match and match.group(1) in numbers:
            children.append(issue)
    return children


@dataclass
class RefillSource:
    """Ask an engine for the next slices of the open epics."""

    ask: Callable[[str], str]
    module_map: Callable[[], str]
    #: None reads origin/main; a check may answer None for a path whose state is unknown.
    exists_on_main: Callable[[str], bool | None] | None = None
    #: The quality hotspot list, worst first; the caller reads it (issue #2343).
    hotspots: Callable[[], Sequence[Hotspot]] = tuple
    #: The project's specification as text, empty when it has none; the caller reads it (issue #4523).
    specification: Callable[[], str] = str
    #: The open board the step last saw, so the epics' children count as naming a requirement (issue #5274).
    _board: Sequence[BoardIssue] = field(default=(), init=False)
    #: The requirement ids the last brief offered; a draft must name one to be filed (issue #6842).
    _offered: tuple[str, ...] = field(default=(), init=False)

    def see_board(self, issues: Sequence[BoardIssue]) -> None:
        """Keep the open issues the step already read; no further read is made."""
        self._board = tuple(issues)

    def __call__(self, epics: Sequence[BoardIssue]) -> Drafted:
        """Draft slices for the epics, dropping one whose new target main already has.

        When every drafted slice is already done, the epics' own lists are
        used up: the engine is asked once more for the next parts, from the
        epics' goals and the module map's entries main lacks (issue #1544).
        """
        listed = "\n\n".join(f"Epic #{e.external_id}: {e.title}\n\n{e.body}" for e in epics)
        requirements = self._requirements(epics)
        module_map = self.module_map()
        top = tuple(self.hotspots())[:HOTSPOT_TOP]
        brief = REFILL_BRIEF.format(
            module_map=module_map,
            epics=listed,
            hotspots=hotspot_lines(top),
            requirements=requirements,
            **TRIAGE_LIMITS,
        )
        unknown: list[tuple[Candidate, str]] = []
        kept, done = self._sort(self.ask(brief), unknown)
        if done and not kept:
            remaining = remaining_modules(module_map, self.exists_on_main or on_main)
            brief = BEYOND_BRIEF.format(
                done="\n".join(f"- {c.title} (epic #{c.epic})" for c in done),
                remaining="\n".join(remaining) or "- (the module map names no missing folder)",
                epics=listed,
                requirements=requirements,
            )
            done_titles = {c.title for c in done}
            more, more_done = self._sort(self.ask(brief), unknown)
            kept = [c for c in more if c.title not in done_titles]
            done += more_done
        sourced, unsourced = self._sourced(kept)
        return Drafted(tuple(sourced), tuple(done), top, tuple(unknown), unsourced)

    def _sourced(self, drafts: Sequence[Candidate]) -> tuple[list[Candidate], _KeptOut]:
        """The drafts with their ``## Source`` section, and those naming no offered id (issue #6842).

        A brief that offered no requirement asks for none, so its drafts pass unchanged.
        """
        if not self._offered:
            return list(drafts), ()
        pairs = [(draft, with_source(draft, self._offered)) for draft in drafts]
        kept = [sourced for _, sourced in pairs if sourced is not None]
        return kept, tuple((draft, NO_SOURCE) for draft, sourced in pairs if sourced is None)

    def redraft(self, candidate: Candidate, fault: str) -> Candidate | None:
        """The engine's second draft of a slice the ready-check refused, or None (issue #2291)."""
        brief = REDRAFT_BRIEF.format(
            fault=fault, title=candidate.title, epic=candidate.epic, body=candidate.body
        )
        try:
            drafts = parse_drafts(self.ask(brief))
        except RuntimeError, OSError, ValueError, KeyError, TypeError:
            return None
        if not drafts:
            return None
        second = drafts[0][0]
        return with_source(second, self._offered) if self._offered else second

    def _requirements(self, epics: Sequence[BoardIssue]) -> str:
        """The brief's part about the specification, judged against the open epics (issue #4523).

        After the list, each requirement an epic names is quoted whole (issue #4584).
        A requirement an open child of an open epic names is covered too (issue #5274),
        and is quoted with the rest, since the list leaves it out (issue #5275).
        """
        spec_text = self.specification()
        texts = [f"{e.title}\n\n{e.body}" for e in epics]
        texts += [f"{c.title}\n\n{c.body}" for c in epic_children(self._board, epics)]
        section = requirements_section(spec_text, texts) + named_requirements_section(spec_text, texts)
        self._offered = tuple(rule for rule in requirement_paragraphs(spec_text) if names_id(section, rule))
        return section

    def _sort(
        self, answer: str, unknown: list[tuple[Candidate, str]]
    ) -> tuple[list[Candidate], list[Candidate]]:
        """The drafts to consider and those main holds; one main cannot be read for joins ``unknown``."""
        kept: list[Candidate] = []
        done: list[Candidate] = []
        exists = self.exists_on_main or on_main
        for candidate, creates in parse_drafts(answer):
            verdict = _verdict(exists, creates)
            if verdict is None:
                unknown.append((candidate, UNKNOWN_ON_MAIN))
            else:
                (done if verdict else kept).append(candidate)
        return kept, done


@dataclass
class RefillStep:
    """The idle lane's refill: bring the free ready stock up to twice the lanes."""

    source: Callable[[Sequence[BoardIssue]], Drafted]
    file_issue: FileIssue
    emit: Emit
    lanes: Callable[[], int]
    every_s: float = REFILL_EVERY_S
    #: The shorter pause after a draft that filed issues, taken while the free stock is below the lanes.
    after_filing_s: float = REFILL_AFTER_FILING_S
    clock: Callable[[], float] = time.monotonic
    #: The wall clock that dates the next draft in the event, for the idle reason (issue #2415).
    wall: Callable[[], float] = time.time
    #: The board read and the drafting session that mend a failing draft (issue #2291).
    mend: DraftMend = field(default_factory=DraftMend)
    #: Reads every open issue, also those being delivered, so a draft that repeats one is not filed.
    read_open: Callable[[], Sequence[BoardIssue]] | None = None
    #: Reads each decision record's status, so a draft under one not accepted waits (issue #3493).
    read_decisions: Callable[[], Mapping[str, str]] | None = None
    #: Hands the source the open board this step was given, before it drafts (issue #5274).
    see_board: Callable[[Sequence[BoardIssue]], None] | None = None
    _last: float | None = field(default=None, init=False)
    _filed_last: bool = field(default=False, init=False)

    def __call__(self, issues: Sequence[BoardIssue], in_flight_files: Sequence[str] = ()) -> list[str]:
        """Refill when the stock is short; return the numbers of the filed issues."""
        lanes = self.lanes()
        free = len(free_ready(issues, in_flight_files))
        if free >= STOCK_PER_LANE * lanes:
            return []
        epics = [issue for issue in issues if TYPE_EPIC_LABEL in issue.labels]
        now = self.clock()
        if not epics or not self._due(now, free, lanes):
            return []
        self._last = now
        if self.see_board is not None:
            self.see_board(issues)
        try:
            drafted = self.source(epics)
            mend = self._seeing_the_board()
        except (RuntimeError, OSError, ValueError, KeyError, TypeError) as error:
            self._filed_last = False
            self.emit("backlog.refill_failed", {"error": str(error)})
            return []
        plan = plan_mended(
            issues, drafted.candidates, lanes=lanes, in_flight_files=in_flight_files, mend=mend
        )
        plan = replace(plan, passed_over=(*plan.passed_over, *drafted.unknown, *drafted.unsourced))
        offered = len(drafted.candidates) + len(drafted.unknown) + len(drafted.unsourced)
        plan = replace(plan, sources=(source_note(EPIC_SOURCE, plan, offered),))
        plan = with_cleanups(plan, drafted.hotspots, issues, in_flight_files, mend)
        filed = refill(plan, self.file_issue, self._emit_with_pause, already_done=drafted.already_done)
        self._filed_last = bool(filed)
        return filed

    def _seeing_the_board(self) -> DraftMend:
        """The mend with every open issue on it, read after the drafting, which can take minutes.

        A board that cannot be read raises, so nothing is filed unchecked (issue #3001).
        """
        mend = self.mend
        if self.read_decisions is not None:
            mend = replace(mend, decisions=tuple(sorted(self.read_decisions().items())))
        if self.read_open is None:
            return mend
        return replace(mend, open_issues=tuple(self.read_open()))

    def _due(self, now: float, free: int, lanes: int) -> bool:
        """Whether the pause since the last draft has run out (issue #2415).

        The full pause follows a draft that filed nothing. After a draft that
        filed issues, the shorter pause applies once the free stock is below
        the lanes, so idle lanes do not wait half an hour for the next slice.
        """
        if self._last is None:
            return True
        short = self._filed_last and free < lanes
        return now - self._last >= (self.after_filing_s if short else self.every_s)

    def _emit_with_pause(self, kind: str, payload: dict[str, object]) -> None:
        """Write the event, naming on the refill the pause chosen and when the next draft may run."""
        if kind == REFILL_EVENT:
            filed = bool(payload.get("filed"))
            pause_s = self.after_filing_s if filed else self.every_s
            next_at = datetime.fromtimestamp(self.wall() + pause_s, tz=UTC).isoformat(timespec="seconds")
            payload = {**payload, "pause": "after_filing" if filed else "empty", "pause_s": pause_s}
            payload["next_draft_at"] = next_at
        self.emit(kind, payload)
