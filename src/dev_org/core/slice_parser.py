"""Slice parser: read and rewrite one issue body in the BOARD-R4 grammar.

One parser must read every issue body (BOARD-R4): the epic line and the
short-name line at the top, then the headed sections a slice carries. This
module is that reader for the parts a split needs -- the criteria word for
word, the expected files, and the dependencies -- plus the two rewrites a
carried-out split performs on the old issue: replacing its criteria and
appending the ``## Split into`` list. It is pure text work with no board or
adapter knowledge, so a test double and the live board read alike.

The grammar follows BOARD-R4 where a split depends on it: CRLF becomes LF,
trailing spaces drop, blank lines and HTML comment lines are ignored, a
section starts at a line that is exactly ``## <Name>``, a criterion is
``- [ ] <text>`` ( ``- [x]`` and ``- [X]`` are ticked) with a two-space
continuation joining its text, a file item is ``- <path>`` (the path may sit
in backticks), and a dependency is ``- #<number>`` followed by words for
people, or the single ``- nothing``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

EPIC_LINE = re.compile(r"^Part of epic #(\d+)$")
SHORT_NAME_LINE = re.compile(r"^Short name: (.+)$")
CRITERION_ITEM = re.compile(r"^- \[([ xX])\] (.+)$")
DEPENDS_ITEM = re.compile(r"^- #(\d+)(?: .*)?$")

#: The heading a carried-out umbrella split appends to the old issue.
SPLIT_INTO_HEADING = "## Split into"

#: A moved-criteria line a split writes under the kept criteria (BOARD-R30).
MOVED_LINE = re.compile(r"^Criteria .+ moved to #(\d+)\.$")

ACCEPTANCE_HEADING = "## Acceptance criteria"


@dataclass(frozen=True)
class Criterion:
    """One acceptance criterion: its number in body order, ticked, and text."""

    n: int
    ticked: bool
    text: str


_BACKTICKED = re.compile(r"`([^`]+)`")


def _is_path_like(token: str) -> bool:
    """Whether one backticked span reads as a file path rather than a text.

    A path travels with a dot or a slash (``dev-org-specification.md``,
    ``skills/x/SKILL.md``); a section, a heading or a rule's name never
    does (``## Cohesion``, ``GIT-R15``). Spaces make a span a phrase, never
    a path, so ``the five rules`` cannot be mistaken for a file.
    """
    if "/" in token or " " in token.strip():
        return "/" in token
    parts = token.split(".")
    return bool(parts[1:]) and not any(part == "" for part in parts)


_DOCUMENT_SUFFIXES = frozenset({".md", ".rst", ".txt", ".adoc"})


def _is_document(path: str) -> bool:
    """Whether ``path`` names a document rather than a source file.

    Only a document is judged by its text: a Markdown, reStructuredText,
    AsciiDoc or plain-text file, or a bare name such as ``CONTEXT``. A
    source file such as ``src/x.py`` stays a code criterion, so the test
    named for it still decides (t-GH-989).
    """
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return True
    return "." + name.rsplit(".", 1)[-1].lower() in _DOCUMENT_SUFFIXES


@dataclass(frozen=True)
class DocCriterion:
    """The file and exact text a documentation criterion says the file must hold.

    ``path`` is the file, relative to the repository root, and ``text`` is
    the section, the heading or the rule's name the criterion requires
    ``path`` to hold (t-GH-989).
    """

    path: str
    text: str


def parse_doc_criterion(
    text: str,
    *,
    expected_files: Collection[str] = (),
) -> DocCriterion | None:
    """Read a documentation criterion as its file and text, or None.

    A documentation criterion is one that names a file and the text that
    file must hold -- a section, a heading or a rule's name -- both written
    in backticks. Such a criterion has no test for dev-org to run, so a
    delivery reads whether the branch added that text to that file instead
    of looking up a named test (t-GH-989).

    Matching is deliberately strict, so a code criterion is never taken for
    one. The text must name exactly one file -- a backticked span that is
    one of the issue's expected files, or that reads as a path -- and
    exactly one other backticked span, the text it must hold. Anything else
    (no path, no text, more than one of either) is not a documentation
    criterion and returns None.
    """
    spans = [span.strip() for span in _BACKTICKED.findall(text) if span.strip()]
    files: list[str] = []
    texts: list[str] = []
    for span in spans:
        if (span in expected_files or _is_path_like(span)) and _is_document(span):
            files.append(span)
        else:
            texts.append(span)
    if len(files) != 1 or len(texts) != 1:
        return None
    return DocCriterion(path=files[0], text=texts[0])


@dataclass(frozen=True)
class SliceForm:
    """What the parser reads from one issue body."""

    epic: int | None
    short_name: str | None
    criteria: tuple[Criterion, ...]
    expected_files: tuple[str, ...]
    depends_on: tuple[int, ...]


def _significant_lines(body: str) -> list[str]:
    """The body's lines with CRLF folded, trailing spaces dropped, blanks and HTML comments gone."""
    folded = body.replace("\r\n", "\n")
    lines: list[str] = []
    in_comment = False
    for raw in folded.splitlines():
        line = raw.rstrip()
        if in_comment:
            in_comment = "-->" not in line
            continue
        stripped = line.lstrip()
        if stripped.startswith("<!--"):
            in_comment = "-->" not in stripped[4:]
            continue
        if line.strip():
            lines.append(line)
    return lines


def _sections(lines: list[str]) -> dict[str, list[str]]:
    """Section lines by heading, text before the first heading under ``""``."""
    sections: dict[str, list[str]] = {"": []}
    heading = ""
    for line in lines:
        if line.startswith("## "):
            heading = line
            sections.setdefault(heading, [])
        else:
            sections[heading].append(line)
    return sections


def parse_slice(body: str) -> SliceForm:
    """Read one issue body as BOARD-R4 reads it (the parts a split needs)."""
    lines = _significant_lines(body)
    epic: int | None = None
    short_name: str | None = None
    top = _sections(lines)[""]
    index = 0
    if top:
        match = EPIC_LINE.match(top[0])
        if match:
            epic = int(match.group(1))
            index = 1
    if index < len(top):
        match = SHORT_NAME_LINE.match(top[index])
        if match:
            short_name = match.group(1).strip()
    sections = _sections(lines)
    return SliceForm(
        epic=epic,
        short_name=short_name,
        criteria=_criteria(sections.get(ACCEPTANCE_HEADING, [])),
        expected_files=_files(sections.get("## Expected files", [])),
        depends_on=_depends(sections.get("## Depends on", [])),
    )


def _criteria(lines: list[str]) -> tuple[Criterion, ...]:
    """The criteria of one section, numbered from 1 in body order."""
    criteria: list[Criterion] = []
    for line in lines:
        match = CRITERION_ITEM.match(line)
        if match:
            criteria.append(
                Criterion(
                    n=len(criteria) + 1,
                    ticked=match.group(1) in {"x", "X"},
                    text=match.group(2).strip(),
                )
            )
        elif line.startswith("  ") and criteria:
            last = criteria[-1]
            criteria[-1] = Criterion(n=last.n, ticked=last.ticked, text=f"{last.text} {line.strip()}")
    return tuple(criteria)


def _files(lines: list[str]) -> tuple[str, ...]:
    """The expected files of one section, backticks removed, order kept."""
    files: list[str] = []
    for line in lines:
        if not line.startswith("- "):
            continue
        name = line[2:].strip().strip("`")
        if name and name not in files:
            files.append(name)
    return tuple(files)


def _depends(lines: list[str]) -> tuple[int, ...]:
    """The dependency numbers of one section; ``- nothing`` reads as none."""
    depends: list[int] = []
    for line in lines:
        match = DEPENDS_ITEM.match(line)
        if match:
            depends.append(int(match.group(1)))
    return tuple(depends)


def criteria_numbers_text(numbers: tuple[int, ...]) -> str:
    """Criterion numbers as words: ``3``, ``3 and 4``, ``3, 4 and 5``."""
    parts = [str(number) for number in numbers]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + f" and {parts[-1]}"


def moved_line(numbers: tuple[int, ...], new_issue: int) -> str:
    """The line that follows the kept criteria naming what moved (BOARD-R30)."""
    noun = "Criterion" if len(numbers) == 1 else "Criteria"
    return f"{noun} {criteria_numbers_text(numbers)} moved to #{new_issue}."


def rewrite_after_split(
    body: str,
    *,
    kept: tuple[Criterion, ...],
    moved: tuple[tuple[tuple[int, ...], int], ...],
    split_into: tuple[tuple[int, str], ...] | None = None,
) -> str:
    """Rewrite an issue body after its split, idempotently.

    The ``## Acceptance criteria`` section becomes the kept criteria (in
    order, ticked as they were) followed by one moved line per new slice.
    Any ``## Split into`` section an earlier partial run appended is taken
    out first, and the fresh list appended when ``split_into`` is given (an
    umbrella that no longer keeps a part itself), so running the rewrite
    twice leaves the body exactly as running it once does. Everything else
    in the body is kept byte for byte.
    """
    without_split_into = _drop_section(body, SPLIT_INTO_HEADING)
    lines = [f"- [{'x' if criterion.ticked else ' '}] {criterion.text}" for criterion in kept]
    lines.extend(moved_line(numbers, new_issue) for numbers, new_issue in moved)
    rewritten = _replace_section(without_split_into, ACCEPTANCE_HEADING, lines)
    if split_into is None:
        return rewritten
    entries = [f"- #{number} {title}".rstrip() for number, title in split_into]
    separator = "" if rewritten.endswith("\n") else "\n"
    return f"{rewritten}{separator}\n{SPLIT_INTO_HEADING}\n\n" + "\n".join(entries) + "\n"


def _drop_section(body: str, heading: str) -> str:
    """The body with one headed section (and its heading) taken out."""
    kept: list[str] = []
    dropping = False
    for line in body.replace("\r\n", "\n").splitlines():
        if line == heading:
            dropping = True
            continue
        if dropping and line.startswith("## "):
            dropping = False
        if not dropping:
            kept.append(line.rstrip())
    text = "\n".join(kept).rstrip()
    return f"{text}\n" if text else ""


def _replace_section(body: str, heading: str, lines: list[str]) -> str:
    """The body with one section's items replaced by ``lines``.

    The heading keeps its place, one blank line follows it, and the items
    stand on their own lines. A moved line that an earlier run already wrote
    is not in ``lines`` twice only: the caller rebuilds the whole section,
    so a stale moved line from a partial run is replaced, never duplicated.
    A body with no such heading gains it before ``## Expected files`` when
    there is one, else at the end.
    """
    text_lines = body.replace("\r\n", "\n").splitlines()
    start = next((i for i, line in enumerate(text_lines) if line.rstrip() == heading), None)
    section = [heading, "", *lines]
    if start is None:
        insert_at = next(
            (i for i, line in enumerate(text_lines) if line.rstrip() == "## Expected files"),
            len(text_lines),
        )
        merged = [*text_lines[:insert_at], *section, "", *text_lines[insert_at:]]
        return "\n".join(merged).rstrip() + "\n"
    end = start + 1
    while end < len(text_lines) and not text_lines[end].startswith("## "):
        end += 1
    merged = [*text_lines[:start], *section, "", *text_lines[end:]]
    return "\n".join(merged).rstrip() + "\n"


# -- the whole grammar, with faults (BOARD-R4, BOARD-R6) ---------------------

#: The section headings of the grammar, in the order the template writes them.
SECTION_NAMES = (
    "## Why",
    "## Source",
    "## Acceptance criteria",
    "## Out of scope",
    "## Expected files",
    "## Depends on",
)

#: Every fault code, in the order BOARD-R6 reports them.
FAULT_ORDER = (
    "no_type",
    "no_priority",
    "long_title",
    "bad_epic",
    "twice",
    "no_why",
    "no_criteria",
    "criteria_count",
    "no_files",
    "bad_file",
    "too_many_files",
    "no_depends",
    "bad_depends",
    "circle",
)

#: Codes that are notes: shown, never holding an issue back (BOARD-R6).
NOTE_CODES = frozenset({"long_title", "criteria_count", "too_many_files"})

#: The words of each code, with a sample value where the words carry one.
FAULT_WORDS = {
    "no_type": "not exactly one type label",
    "no_priority": "not exactly one priority",
    "long_title": "title over 60 characters",
    "bad_epic": "#10 is not an epic",
    "twice": "a section stands twice",
    "no_why": "does not say why",
    "no_criteria": "no acceptance criteria",
    "criteria_count": "4 criteria, not 2 or 3",
    "no_files": "no list of files",
    "bad_file": "a file line is not a path",
    "too_many_files": "9 files, at most 8",
    "no_depends": "no Depends on list",
    "bad_depends": "#99 is not an issue here",
    "circle": "a circle of dependencies",
}

#: The two labels that say what an issue is (BOARD-R9).
TYPE_LABELS = frozenset({"type:delivery", "type:epic"})

#: The three labels that say how urgent a delivery is (BOARD-R9).
PRIORITY_LABELS = frozenset({"prio:1", "prio:2", "prio:3"})

#: BOARD-R5's first-guess counts and the title's limit in code points.
TITLE_MAX = 60
CRITERIA_MIN = 2
CRITERIA_MAX = 3
FILES_MAX = 8

_FILE_ITEM = re.compile(r"^- (.+)$")
_DEPENDS_ITEM = re.compile(r"^- #(\d+)(?: [A-Za-z].*)?$")
_CONTINUATION = re.compile(r"^  (.*)$")


@dataclass(frozen=True)
class Fault:
    """One fault or note: its BOARD-R6 code and the words shown for it."""

    code: str
    words: str


@dataclass(frozen=True)
class ParsedSlice:
    """One issue body read by the whole grammar, with its faults and notes.

    ``form`` is the shape BOARD-R41 and BOARD-E15 give: the faults and notes
    as ``{"code", "words"}``, the criteria as ``{"n", "ticked", "text"}``,
    and the two lists. An issue with no fault is a slice (BOARD-R6).
    """

    epic: int | None
    short_name: str | None
    why: str | None
    criteria: tuple[Criterion, ...]
    expected_files: tuple[str, ...]
    depends_on: tuple[int, ...]
    faults: tuple[Fault, ...] = ()
    notes: tuple[Fault, ...] = ()

    @property
    def is_slice(self) -> bool:
        """Whether the body follows the grammar: no fault (notes may stand)."""
        return not self.faults

    @property
    def form(self) -> dict[str, object]:
        """The form fields as BOARD-E15 shows them."""
        return {
            "faults": [_as_dict(fault) for fault in self.faults],
            "notes": [_as_dict(fault) for fault in self.notes],
            "criteria": [
                {"n": criterion.n, "ticked": criterion.ticked, "text": criterion.text}
                for criterion in self.criteria
            ],
            "expected_files": list(self.expected_files),
            "depends_on": list(self.depends_on),
        }


def _as_dict(fault: Fault) -> dict[str, str]:
    """One fault as ``{"code", "words"}``."""
    return {"code": fault.code, "words": fault.words}


def _read_sections(lines: list[str]) -> tuple[list[str], dict[str, list[list[str]]]]:
    """The top lines and every section's copies, by exact heading."""
    top: list[str] = []
    sections: dict[str, list[list[str]]] = {}
    current: list[str] | None = None
    for line in lines:
        if line.startswith("## "):
            current = []
            sections.setdefault(line, []).append(current)
        elif current is None:
            top.append(line)
        else:
            current.append(line)
    return top, sections


def _one(sections: dict[str, list[list[str]]], name: str) -> list[str] | None:
    """The lines of one section, or None when it is missing or stands twice."""
    copies = sections.get(name, [])
    return copies[0] if len(copies) == 1 else None


def _valid_path(path: str) -> bool:
    """Whether one file item is a path under the rule of BOARD-R4."""
    if not path or path.startswith("/") or " " in path or "\\" in path:
        return False
    if any(character in path for character in "*?["):
        return False
    parts = path[:-1].split("/") if path.endswith("/") else path.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def _read_criteria(lines: list[str] | None) -> tuple[tuple[Criterion, ...], bool]:
    """One criteria section: the items, and whether it is free of faults."""
    if lines is None:
        return (), False
    criteria: list[Criterion] = []
    clean = True
    for line in lines:
        match = CRITERION_ITEM.match(line)
        if match:
            criteria.append(
                Criterion(
                    n=len(criteria) + 1,
                    ticked=match.group(1) in {"x", "X"},
                    text=match.group(2).strip(),
                )
            )
            continue
        continuation = _CONTINUATION.match(line)
        if continuation and criteria:
            last = criteria[-1]
            joined = f"{last.text} {continuation.group(1).strip()}"
            criteria[-1] = Criterion(n=last.n, ticked=last.ticked, text=joined)
            continue
        clean = False
    return tuple(criteria), clean and bool(criteria)


def _read_files(lines: list[str] | None) -> tuple[tuple[str, ...], bool]:
    """One expected-files section: the paths, and whether every line was one."""
    if lines is None:
        return (), True
    files: list[str] = []
    clean = True
    for line in lines:
        match = _FILE_ITEM.match(line)
        if not match:
            clean = False
            continue
        raw = match.group(1).strip()
        if raw.startswith("`") and raw.endswith("`") and len(raw) > 1:
            raw = raw[1:-1]
        path = raw
        if not _valid_path(path) or path in files:
            clean = False
            continue
        files.append(path)
    return tuple(files), clean


def _read_depends(lines: list[str] | None) -> tuple[tuple[int, ...], bool]:
    """One depends section: the numbers, and whether the section is well formed."""
    if lines is None:
        return (), False
    depends: list[int] = []
    nothing = False
    clean = True
    for line in lines:
        if line == "- nothing":
            nothing = True
            continue
        match = _DEPENDS_ITEM.match(line)
        if match:
            depends.append(int(match.group(1)))
        else:
            clean = False
    if not depends and not nothing:
        clean = False
    if nothing and depends:
        clean = False
    return tuple(depends), clean


def parse_issue(  # noqa: C901, PLR0912, PLR0913, PLR0915 - one walk over every part of the grammar
    body: str,
    *,
    title: str = "",
    labels: Iterable[str] = (),
    epic_numbers: Collection[int] | None = None,
    known_issues: Collection[int] | None = None,
    self_number: int | None = None,
    dependency_graph: Mapping[int, Iterable[int]] | None = None,
) -> ParsedSlice:
    """Read one issue body by the whole grammar of BOARD-R4 (BOARD-R6).

    The body gives the epic line, the short-name line and the six sections.
    ``labels`` add the two facts the body cannot carry: the type and the
    priority. ``epic_numbers``, ``known_issues`` and ``dependency_graph``
    are the board facts for ``bad_epic``, ``bad_depends`` and ``circle``;
    when one is None that check cannot be made and is left out, never
    guessed. Every fault is reported once, in the order of BOARD-R6.
    """
    lines = _significant_lines(body)
    top, sections = _read_sections(lines)
    found: dict[str, str] = {}

    if any(len(sections.get(name, ())) > 1 for name in SECTION_NAMES):
        found["twice"] = FAULT_WORDS["twice"]

    epic: int | None = None
    short_name: str | None = None
    index = 0
    if top:
        match = EPIC_LINE.match(top[0])
        if match:
            epic = int(match.group(1))
            index = 1
    if index < len(top):
        match = SHORT_NAME_LINE.match(top[index])
        if match:
            short_name = match.group(1).strip()

    if epic is not None and epic_numbers is not None and epic not in epic_numbers:
        found["bad_epic"] = f"#{epic} is not an epic"

    label_set = set(labels)
    types = sorted(label_set & TYPE_LABELS)
    if len(types) != 1:
        found["no_type"] = FAULT_WORDS["no_type"]
    if types != ["type:epic"] and len(label_set & PRIORITY_LABELS) != 1:
        found["no_priority"] = FAULT_WORDS["no_priority"]

    why_lines = _one(sections, "## Why")
    why = "\n".join(why_lines) if why_lines is not None else None
    if not why or not why.strip():
        found["no_why"] = FAULT_WORDS["no_why"]
        why = None

    criteria, criteria_ok = _read_criteria(_one(sections, "## Acceptance criteria"))
    if not criteria_ok:
        found["no_criteria"] = FAULT_WORDS["no_criteria"]

    expected_files, files_ok = _read_files(_one(sections, "## Expected files"))
    if not expected_files:
        found["no_files"] = FAULT_WORDS["no_files"]
    if not files_ok:
        found["bad_file"] = FAULT_WORDS["bad_file"]

    depends_on, depends_ok = _read_depends(_one(sections, "## Depends on"))
    if not depends_ok:
        found["no_depends"] = FAULT_WORDS["no_depends"]
    if known_issues is not None:
        for number in depends_on:
            if number not in known_issues:
                found["bad_depends"] = f"#{number} is not an issue here"
                break
    if self_number is not None and _leads_back(self_number, depends_on, dependency_graph):
        found["circle"] = FAULT_WORDS["circle"]

    notes: dict[str, str] = {}
    if len(title) > TITLE_MAX:
        notes["long_title"] = FAULT_WORDS["long_title"]
    if criteria_ok and len(criteria) not in (CRITERIA_MIN, CRITERIA_MAX):
        noun = "criterion" if len(criteria) == 1 else "criteria"
        notes["criteria_count"] = f"{len(criteria)} {noun}, not 2 or 3"
    if len(expected_files) > FILES_MAX:
        notes["too_many_files"] = f"{len(expected_files)} files, at most 8"

    return ParsedSlice(
        epic=epic,
        short_name=short_name,
        why=why,
        criteria=criteria,
        expected_files=expected_files,
        depends_on=depends_on,
        faults=tuple(Fault(code, found[code]) for code in FAULT_ORDER if code in found),
        notes=tuple(Fault(code, notes[code]) for code in FAULT_ORDER if code in notes),
    )


def _leads_back(
    self_number: int,
    depends_on: tuple[int, ...],
    graph: Mapping[int, Iterable[int]] | None,
) -> bool:
    """Whether following the dependencies from this issue leads back to it."""
    stack = list(depends_on)
    seen: set[int] = set()
    while stack:
        number = stack.pop()
        if number == self_number:
            return True
        if number in seen:
            continue
        seen.add(number)
        if graph is not None:
            stack.extend(graph.get(number, ()))
    return False


#: The faults a body's own sections can earn (BOARD-R6), judged with neither
#: labels nor the board. The type and priority are labels, not body text, and
#: the epic and dependency checks need the board, so a body checked alone
#: never guesses them. ``issue-check --file`` keeps exactly this set (GH-566).
BODY_FAULT_CODES = frozenset({"twice", "no_why", "no_criteria", "no_files", "bad_file", "no_depends"})


def parse_body(body: str) -> ParsedSlice:
    """Read one issue body by its section grammar alone, with no labels or board.

    This is the write-path check (GH-566): the faults a body's own six
    sections can earn, in the order BOARD-R6 reports them — a section standing
    twice, no ``## Why``, no acceptance criteria, no expected-files list (or a
    line that is not a path), and no ``## Depends on`` list. The ``no_type``
    and ``no_priority`` faults are left out because the type and priority are
    labels, never body text, and ``bad_epic``/``bad_depends``/``circle`` are
    left out because they need the board's facts; a body checked alone
    reports neither, so a well-formed body passes the grammar. The notes a
    body can earn (an over-large criteria count, too many expected files) are
    kept.
    """
    parsed = parse_issue(body)
    return ParsedSlice(
        epic=parsed.epic,
        short_name=parsed.short_name,
        why=parsed.why,
        criteria=parsed.criteria,
        expected_files=parsed.expected_files,
        depends_on=parsed.depends_on,
        faults=tuple(fault for fault in parsed.faults if fault.code in BODY_FAULT_CODES),
        notes=parsed.notes,
    )


__all__ = [
    "ACCEPTANCE_HEADING",
    "BODY_FAULT_CODES",
    "FAULT_ORDER",
    "FAULT_WORDS",
    "NOTE_CODES",
    "PRIORITY_LABELS",
    "SECTION_NAMES",
    "SPLIT_INTO_HEADING",
    "TYPE_LABELS",
    "Criterion",
    "DocCriterion",
    "Fault",
    "ParsedSlice",
    "SliceForm",
    "criteria_numbers_text",
    "moved_line",
    "parse_body",
    "parse_doc_criterion",
    "parse_issue",
    "parse_slice",
    "rewrite_after_split",
]
