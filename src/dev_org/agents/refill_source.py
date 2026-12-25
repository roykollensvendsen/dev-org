"""The idle lane's refill: an engine drafts the next slices of the open epics (issue #1531).

The core's :mod:`dev_org.core.backlog_refill` decides *which* candidate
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
import re
import subprocess
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.backlog_refill import (
    REFILL_EVENT,
    STOCK_PER_LANE,
    Candidate,
    DraftMend,
    free_ready,
    plan_mended,
    refill,
    source_note,
)
from dev_org.core.labels import TYPE_EPIC_LABEL
from dev_org.core.refill_hotspots import EPIC_SOURCE, HOTSPOT_TOP, Hotspot, hotspot_lines, with_cleanups
from dev_org.core.slice_parser import CRITERIA_MAX, FILES_MAX, TITLE_MAX

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.backlog_refill import Emit, FileIssue
    from dev_org.core.board import BoardIssue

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

Open epics:

{epics}
"""


BEYOND_BRIEF = """Every slice you drafted is already done on main:

{done}

The epics' own lists are used up. Draft the next parts instead, from each
epic's goal and from the module map's entries that main does not hold yet:

{remaining}

Do not draft a slice whose title or new files are listed above as done.
Answer in the same ```json form as before.

Open epics:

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

#: A cited requirement, limit, example or decision of a project-start specification: ``R3``, ``L1``.
#: A full identifier such as ``LOG-R3`` is not one, so the letter must not follow an uppercase prefix.
_CITED = re.compile(r"(?<![A-Z]-)\b([RELD])(\d+)\b")
#: The start of one specification block: ``**R3.**``, ``**E2 (R3).**``, ``**L1.**``, ``**D5 (open).**``.
_BLOCK_ID = re.compile(r"^\s*(?:> )?\*\*([RELD])(\d+)(?: \(([^)]*)\))?\.\*\*")
#: The requirement an example names in its caption, as in ``**E2 (R3).**``.
_REF_OF = re.compile(r"\(([RELD]\d+)\)")


def remaining_modules(module_map: str, exists: Callable[[str], bool]) -> list[str]:
    """The module map's proposed folders that main does not hold yet, one line each (issue #1544)."""
    lines = []
    for row in module_map.splitlines():
        match = _ROW.match(row)
        if match and not exists(match.group(2)):
            name, folder, why = match.groups()
            lines.append(f"- {name} ({folder}): {why}")
    return lines


def cited_numbers(text: str) -> list[str]:
    """The requirement numbers the text names, in the order they appear (issue #4310).

    A project-start specification (docs/design/project-start.md) numbers its
    requirements ``R<n>``, its limits ``L<n>``, its examples ``E<n>`` and its
    decisions ``D<n>``. An epic's ``done when`` bullets name the ones it covers.
    """
    seen: list[str] = []
    for letter, number in _CITED.findall(text):
        ident = f"{letter}{number}"
        if ident not in seen:
            seen.append(ident)
    return seen


def _spec_blocks(spec: str) -> dict[str, str]:
    """Each identifier block of a project-start specification, ``R3`` -> its full text."""
    blocks: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in spec.splitlines():
        match = _BLOCK_ID.match(line)
        if match:
            if current is not None and buffer:
                blocks[current] = "\n".join(buffer)
            current = f"{match.group(1)}{match.group(2)}"
            buffer = [line]
        elif current is not None:
            buffer.append(line)
    if current is not None and buffer:
        blocks[current] = "\n".join(buffer)
    return blocks


def _example_of(raw: str) -> str | None:
    """The requirement an example's caption names, as ``R3`` for ``**E2 (R3).**``, or None."""
    match = _REF_OF.search(raw.splitlines()[0])
    return match.group(1) if match else None


def _refs_in(text: str) -> set[str]:
    """The requirement numbers a block names in its text, as ``{"R3", "D5"}``."""
    return {f"{letter}{number}" for letter, number in _CITED.findall(text)}


def spec_excerpt(spec: str, cited: Sequence[str]) -> tuple[str, tuple[str, ...]]:
    """The cited requirements' full text, with their examples and the decisions they name (issue #4310).

    Returns ``(text, missing)``: ``text`` is the blocks a draft can build on,
    and ``missing`` the cited numbers the specification does not hold. A
    requirement's block is followed by the examples whose caption names it and
    by the decisions that name it or that it names. Nothing is made up for a
    number the specification does not hold; it is only reported.
    """
    if not spec.strip():
        return "", ()
    blocks = _spec_blocks(spec)
    if not blocks:
        return "", tuple(cited)
    examples_by, decisions_by, decisions = _spec_index(blocks)
    chosen: list[str] = []
    missing: list[str] = []
    for ident in cited:
        if ident not in blocks:
            missing.append(ident)
            continue
        chosen.append(blocks[ident])
        if ident[0] in "RL":
            chosen.extend(blocks[ex] for ex in examples_by.get(ident, ()))
            chosen.extend(blocks[d] for d in sorted(decisions_by.get(ident, ())))
            chosen.extend(blocks[d] for d in sorted(_refs_in(blocks[ident]) & decisions))
    seen: list[str] = []
    for block in chosen:
        if block not in seen:
            seen.append(block)
    return "\n\n".join(seen), tuple(missing)


def _spec_index(
    blocks: Mapping[str, str],
) -> tuple[dict[str, list[str]], dict[str, set[str]], set[str]]:
    """The examples by the requirement they name, the decisions by what they name, and the decisions."""
    examples_by: dict[str, list[str]] = {}
    decisions_by: dict[str, set[str]] = {}
    decisions = {ident for ident in blocks if ident.startswith("D")}
    for ident, raw in blocks.items():
        if ident.startswith("E"):
            requirement = _example_of(raw)
            if requirement is not None and requirement in blocks:
                examples_by.setdefault(requirement, []).append(ident)
        elif ident.startswith("D"):
            for ref in _refs_in(raw) & set(blocks):
                if ref[0] in "RL":
                    decisions_by.setdefault(ref, set()).add(ident)
    return examples_by, decisions_by, decisions


@dataclass(frozen=True)
class Drafted:
    """What the source drafted: the slices to consider and those main already holds."""

    candidates: tuple[Candidate, ...] = ()
    already_done: tuple[Candidate, ...] = ()
    #: The top of the hotspot list the brief named, for a cleanup when the epics run dry (issue #2343).
    hotspots: tuple[Hotspot, ...] = ()
    #: The requirement numbers the epics named that the specification does not hold (issue #4310).
    spec_missing: tuple[str, ...] = ()


def on_main(path: str) -> bool:
    """Whether ``origin/main`` holds the file or folder, read from the checkout's git."""
    result = subprocess.run(
        ["/usr/bin/env", "git", "cat-file", "--batch-check"],
        input=f"origin/main:{path.rstrip('/')}\n",
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0 and not result.stdout.strip().endswith("missing")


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


@dataclass
class RefillSource:
    """Ask an engine for the next slices of the open epics."""

    ask: Callable[[str], str]
    module_map: Callable[[], str]
    exists_on_main: Callable[[str], bool] | None = None  # None reads origin/main
    #: The quality hotspot list, worst first; the caller reads it (issue #2343).
    hotspots: Callable[[], Sequence[Hotspot]] = tuple
    #: The project's specification text, which the caller reads; empty when it is missing (issue #4310).
    spec: Callable[[], str] = str

    def __call__(self, epics: Sequence[BoardIssue]) -> Drafted:
        """Draft slices for the epics, dropping one whose new target main already has.

        When every drafted slice is already done, the epics' own lists are
        used up: the engine is asked once more for the next parts, from the
        epics' goals and the module map's entries main lacks (issue #1544).
        The brief carries the full text of the requirements the epics name,
        so a draft rests on them and not on a guess (issue #4310).
        """
        listed = "\n\n".join(f"Epic #{e.external_id}: {e.title}\n\n{e.body}" for e in epics)
        module_map = self.module_map()
        top = tuple(self.hotspots())[:HOTSPOT_TOP]
        brief = REFILL_BRIEF.format(
            module_map=module_map, epics=listed, hotspots=hotspot_lines(top), **TRIAGE_LIMITS
        )
        spec_section, missing = self._spec_section(listed)
        if spec_section:
            brief += "\n\n" + spec_section
        kept, done = self._sort(self.ask(brief))
        if done and not kept:
            remaining = remaining_modules(module_map, self.exists_on_main or on_main)
            brief = BEYOND_BRIEF.format(
                done="\n".join(f"- {c.title} (epic #{c.epic})" for c in done),
                remaining="\n".join(remaining) or "- (the module map names no missing folder)",
                epics=listed,
            )
            if spec_section:
                brief += "\n\n" + spec_section
            done_titles = {c.title for c in done}
            more, more_done = self._sort(self.ask(brief))
            kept = [c for c in more if c.title not in done_titles]
            done += more_done
        return Drafted(tuple(kept), tuple(done), top, tuple(missing))

    def _spec_section(self, listed: str) -> tuple[str, tuple[str, ...]]:
        """The cited requirements' text for the brief, and the numbers the spec does not hold (issue #4310).

        With no specification, or none that the epics cite, the question to
        the engine is the same as today: the section is empty.
        """
        spec = self.spec()
        if not spec.strip():
            return "", ()
        excerpt, missing = spec_excerpt(spec, cited_numbers(listed))
        if not excerpt:
            return "", missing
        return "The specification, the requirements these epics name:\n\n" + excerpt, missing

    def redraft(self, candidate: Candidate, fault: str) -> Candidate | None:
        """The engine's second draft of a slice the ready-check refused, or None (issue #2291)."""
        brief = REDRAFT_BRIEF.format(
            fault=fault, title=candidate.title, epic=candidate.epic, body=candidate.body
        )
        try:
            drafts = parse_drafts(self.ask(brief))
        except RuntimeError, OSError, ValueError, KeyError, TypeError:
            return None
        return drafts[0][0] if drafts else None

    def _sort(self, answer: str) -> tuple[list[Candidate], list[Candidate]]:
        kept: list[Candidate] = []
        done: list[Candidate] = []
        exists = self.exists_on_main or on_main
        for candidate, creates in parse_drafts(answer):
            (done if any(exists(path) for path in creates) else kept).append(candidate)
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
        plan = replace(
            plan,
            sources=(source_note(EPIC_SOURCE, plan, len(drafted.candidates)),),
            spec_missing=drafted.spec_missing,
        )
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
