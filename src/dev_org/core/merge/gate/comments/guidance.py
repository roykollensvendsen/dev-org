"""The ``not-a-slice`` note of BOARD-R40, and the guidance text it carries.

A ready issue that is no slice gets one note naming its faults in
BOARD-R6 order, and under them what to mend for the first fault, with
that part of the template written as it should be. The sentence helpers
and the writer it shares with the other kinds stand in the package,
:mod:`dev_org.core.merge.gate.comments`, which they are read from when a note is
written.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING

from dev_org.core.merge.gate import comments

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from dev_org.core.merge.gate.comments import CommentBoard, FaultInput


def _fault_parts(fault: FaultInput) -> tuple[str, str]:
    """One fault's code and words, however its producer handed it over."""
    if isinstance(fault, tuple):
        code, words = fault
        return str(code), str(words)
    if isinstance(fault, Mapping):
        return str(fault.get("code", "")), str(fault.get("words", ""))
    return str(fault.code), str(fault.words)


def _normalized_faults(faults: Iterable[FaultInput]) -> tuple[tuple[str, str], ...]:
    """The faults as ``(code, words)`` pairs: notes out, BOARD-R6 order in."""
    pairs: list[tuple[str, str]] = []
    for fault in faults:
        code, words = _fault_parts(fault)
        if code in comments.NOTE_CODES:
            continue
        if code not in comments.FAULT_ORDER:
            msg = f"unknown fault code {code!r}"
            raise comments.CommentFormatError(msg)
        pairs.append((code, words or comments.FAULT_WORDS.get(code, "")))
    pairs.sort(key=lambda pair: comments.FAULT_ORDER.index(pair[0]))
    return tuple(pairs)


def _section_lines(body: str, heading: str) -> list[str]:
    """The lines of one section of a body, headings excluded."""
    inside = False
    collected: list[str] = []
    for raw in body.replace("\r\n", "\n").splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            if inside:
                break
            inside = line == heading
            continue
        if inside and line.strip():
            collected.append(line)
    return collected


def _looks_like_path(token: str) -> bool:
    """Whether one word could be a path as BOARD-R4 reads one (a guide only)."""
    path = token.strip().strip("`").strip(",.;:\"'")
    if _refused_path_form(path):
        return False
    parts = path.removesuffix("/").split("/")
    if not _plain_parts(parts):
        return False
    return "/" in path or "." in path


def _refused_path_form(path: str) -> bool:
    """Whether a word is empty, absolute, a flag, a number, or holds a space or pattern."""
    if not path or path.startswith(("/", "-", "#")):
        return True
    return any(character in path for character in " \\*?[")


def _plain_parts(parts: list[str]) -> bool:
    """Whether no part of a path is empty, the current folder, or the parent folder."""
    return all(part not in {"", ".", ".."} for part in parts)


def _paths_in(lines: Iterable[str]) -> list[str]:
    """The paths a section already names, as items or in its prose, in order."""
    found: list[str] = []
    for line in lines:
        stripped = line.strip()
        candidate = stripped[2:].strip() if stripped.startswith("- ") else stripped
        for token in candidate.replace("`", " ").replace(",", " ").split():
            if _looks_like_path(token) and token.strip("`.,:;\"'") not in found:
                found.append(token.strip("`.,:;\"'"))
    return found


def _dependency_numbers(lines: Iterable[str]) -> list[int]:
    """The issue numbers a Depends-on section names, in body order."""
    numbers: list[int] = []
    for line in lines:
        match = re.match(r"^- #(\d+)", line.strip())
        if match:
            numbers.append(int(match.group(1)))
    return numbers


def _quoted(line: str) -> list[str]:
    """One line of the issue's own words, in quotation marks (BOARD-R24)."""
    wrapped = comments.wrap_words(" ".join(line.split()), '"', "")
    if wrapped:
        wrapped[-1] = f'{wrapped[-1]}"'
    return wrapped


def _template_block(heading: str, items: Sequence[str]) -> list[str]:
    """The template part written as it should be, indented by four spaces."""
    return [f"    {heading}", *[f"    {item}" for item in items]]


def _written_like(issue: int) -> list[str]:
    """The line that hands over to the template block (BOARD-E13)."""
    return comments.wrap_paragraph(f"Written like this, the loop picks #{issue} at its next look:")


def _label_guidance(code: str) -> list[str]:
    """What to mend when a label fault comes first: the labels, written right."""
    options: tuple[str, ...]
    if code == "no_type":
        options = ("type:delivery", "type:epic")
        keep = "Keep exactly one of the two."
    else:
        options = ("prio:1", "prio:2", "prio:3")
        keep = "Keep exactly one of the three."
    listed = ", ".join(f"`{option}`" for option in options[:-1]) + f" and `{options[-1]}`"
    lead = "It" if code == "no_type" else "A delivery"
    lines = comments.wrap_paragraph(f"{lead} should carry exactly one of {listed}:")
    lines.append("")
    lines.extend(f"    {option}" for option in options)
    lines.append("")
    lines.extend(comments.wrap_paragraph(keep))
    return lines


def _top_guidance(code: str, *, issue: int, body: str) -> list[str]:
    """What to mend for bad_epic, twice, no_why and no_criteria."""
    if code == "bad_epic":
        lines = comments.wrap_paragraph("Its epic line should stand first, naming an epic:")
        significant = [line.strip() for line in body.splitlines() if line.strip()]
        if significant and significant[0].startswith("Part of epic"):
            lines.append("")
            lines.extend(_quoted(significant[0]))
        lines.append("")
        lines.extend(_written_like(issue))
        lines.append("")
        lines.extend(_template_block("Part of epic #<number>", []))
        return lines
    if code == "twice":
        lines = comments.wrap_paragraph("A section of the template stands twice, and neither copy is read:")
        lines.append("")
        lines.extend(_written_like(issue))
        lines.append("")
        lines.extend([f"    {heading}" for heading in comments.SECTION_HEADINGS])
        lines.append("")
        lines.extend(comments.wrap_paragraph("Keep one copy of each heading."))
        return lines
    if code == "no_why":
        lines = comments.wrap_paragraph("It should say why, in words a stranger can follow:")
        lines.append("")
        lines.extend(_written_like(issue))
        lines.append("")
        placeholder = "<what is wrong or missing, in words a stranger can follow>"
        lines.extend(_template_block("## Why", ["", placeholder]))
        return lines
    lines = comments.wrap_paragraph("Under `## Acceptance criteria` each criterion stands on its own line:")
    lines.append("")
    lines.extend(_written_like(issue))
    lines.append("")
    items = ["- [ ] <one criterion someone can check>", "- [ ] <a second criterion someone can check>"]
    lines.extend(_template_block("## Acceptance criteria", items))
    lines.append("")
    lines.extend(comments.wrap_paragraph("Add one line for each criterion."))
    return lines


def _files_guidance(code: str, *, issue: int, body: str) -> list[str]:
    """What to mend for no_files and bad_file, naming the paths the body names."""
    section = _section_lines(body, "## Expected files")
    paths = _paths_in(section)
    lines, quoted = _files_opening(code, section)
    lines.extend(quoted)
    if not quoted:
        lines.append("")
    lines.extend(_written_like(issue))
    lines.append("")
    items = [f"- {path}" for path in paths] or ["- <one path on each line>"]
    lines.extend(_template_block("## Expected files", items))
    lines.append("")
    lines.extend(comments.wrap_paragraph("Add one line for each further file."))
    return lines


def _files_opening(code: str, section: list[str]) -> tuple[list[str], list[str]]:
    """The sentence that names what is wrong, and the issue's line it quotes."""
    prose = [line.strip() for line in section if not line.strip().startswith("- ")]
    if code == "no_files" and prose:
        sentence = "Under `## Expected files` it has one line of prose, not one path on each line:"
        return comments.wrap_paragraph(sentence), _quoted(prose[0])
    bad_items = _bad_file_items(section)
    if bad_items:
        sentence = "Under `## Expected files` each line should be one path:"
        return comments.wrap_paragraph(sentence), _quoted(bad_items[0])
    sentence = "It has no `## Expected files` section with one path on each line:"
    return comments.wrap_paragraph(sentence), []


def _bad_file_items(section: list[str]) -> list[str]:
    """The list items of a section that do not look like one path each."""
    items = [line.strip() for line in section if line.strip().startswith("- ")]
    return [item for item in items if not _looks_like_path(item[2:])]


def _depends_guidance(code: str, words: str, *, issue: int, body: str) -> list[str]:
    """What to mend for no_depends, bad_depends and circle."""
    section = _section_lines(body, "## Depends on")
    numbers = _dependency_numbers(section)
    if code == "bad_depends":
        lines = comments.wrap_paragraph(f"Each dependency should name an issue here: {words}.")
        bad_line = next((line.strip() for line in section if re.search(r"#\d+", line)), "")
        if bad_line:
            lines.append("")
            lines.extend(_quoted(bad_line))
    elif code == "circle":
        lines = comments.wrap_paragraph("Following its dependencies should not lead back to it:")
    else:
        sentence = "It should end with a `## Depends on` list, or `- nothing`"
        lines = comments.wrap_paragraph(f"{sentence} when it depends on nothing:")
    lines.append("")
    lines.extend(_written_like(issue))
    lines.append("")
    items = [f"- #{number}" for number in numbers] or ["- nothing"]
    lines.extend(_template_block("## Depends on", items))
    return lines


def _guidance_lines(code: str, words: str, *, issue: int, body: str) -> list[str]:
    """What to mend for the first fault, with its template part written right."""
    if code in {"no_type", "no_priority", "two_priorities"}:
        return _label_guidance(code)
    if code in {"no_files", "bad_file"}:
        return _files_guidance(code, issue=issue, body=body)
    if code in {"no_depends", "bad_depends", "circle"}:
        return _depends_guidance(code, words, issue=issue, body=body)
    return _top_guidance(code, issue=issue, body=body)


def render_not_a_slice_comment(
    issue: int,
    faults: Iterable[FaultInput],
    *,
    body: str = "",
) -> str:
    """The ``not-a-slice`` comment of BOARD-R40, faults in BOARD-R6 order."""
    pairs = _normalized_faults(faults)
    if not pairs:
        msg = "a not-a-slice note needs at least one fault"
        raise comments.CommentFormatError(msg)
    lines = [f"{comments.OPENINGS[comments.NOT_A_SLICE]} #{issue} is marked ready, but it is not a slice:"]
    for _code, words in pairs:
        lines.extend(comments.item_lines("- ", words))
    lines.append("")
    first_code, first_words = pairs[0]
    lines.extend(_guidance_lines(first_code, first_words, issue=issue, body=body))
    codes = " ".join(code for code, _words in pairs)
    return comments.finish(lines, comments.NOT_A_SLICE, codes)


def _labels_of(row: Mapping[str, object]) -> tuple[str, ...]:
    """An issue row's label names, whether names or API objects."""
    raw = row.get("labels")
    if not isinstance(raw, list):
        return ()
    labels: list[str] = []
    for item in raw:
        if isinstance(item, str):
            labels.append(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            labels.append(str(item["name"]))
    return tuple(labels)


def maybe_write_not_a_slice(
    board: CommentBoard,
    issue: int,
    faults: Iterable[FaultInput],
) -> comments.PostResult:
    """Write the ``not-a-slice`` note for a ready issue that is no slice.

    Only a delivery the operator marked ``ready`` gets the note, and a
    new one only when its fault codes differ from the newest such line
    already on the issue (BOARD-R40) -- so a loop that looks again
    writes nothing twice. The note changes no label.
    """
    row = board.read_issue(str(issue))
    labels = _labels_of(row)
    if "type:epic" in labels:
        return comments.PostResult(posted=False, kind=comments.NOT_A_SLICE, reason="epic")
    if comments.READY_LABEL not in labels:
        return comments.PostResult(posted=False, kind=comments.NOT_A_SLICE, reason="not_ready")
    pairs = _normalized_faults(faults)
    if not pairs:
        return comments.PostResult(posted=False, kind=comments.NOT_A_SLICE, reason="no_faults")
    codes = tuple(code for code, _words in pairs)
    if comments.newest_not_a_slice_codes(board.issue_comments(str(issue))) == codes:
        return comments.PostResult(posted=False, kind=comments.NOT_A_SLICE, reason="unchanged")
    body_text = str(row.get("body") or "")
    body = render_not_a_slice_comment(issue, pairs, body=body_text)
    return comments.post_comment(board, issue, body, kind=comments.NOT_A_SLICE)
