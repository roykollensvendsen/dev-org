#!/usr/bin/env python3
"""Say whether a pull request body opens on its intent and follows the one layout.

Most pull requests here opened on how the change was made, on rule numbers or
on file names. A reader then had to start a session to learn what a change
was for. Of the 40 pull requests merged before 11 December 2026, 11 opened on
an intent. The layout every body follows, by people and by dev-org alike, is
the one in the pull request template and the commits page of the
specification:

    Status / Needs you / Written by     (dev-org's own three lines; optional)
    ## Intent
    ## What changed
    ## Acceptance criteria              (optional)
    ## What a reviewer should push on   (optional; or What happens next)
    ## How it was checked
    ## The details, for whoever maintains this
    Closes #N   |   Part of #N, which stays open.   |   No issue: <reason>

The form is checked and blocks: what can be measured without judgement. The
prose only warns, since how plain a sentence is stays a judgement:

    python scripts/check_pr_body.py --file body.md
    PR_BODY="$(cat body.md)" python scripts/check_pr_body.py
    python scripts/check_pr_body.py --warn-only --file body.md

When the issue holds a ``## Decisions`` section, pass its body with
``--issue-file issue.md`` (or ``ISSUE_BODY``): the PR must then say
``Decisions kept: <the decision>`` once for each line (issue #1135).

When the issue names a command under ``## How to try it``, the same issue body
makes ``## How it was checked`` show that command and, in a code block, the
first lines it printed (issue #2855).
"""

from __future__ import annotations

import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import readable

INTENT = "## Intent"
REQUIRED = (
    "## Intent",
    "## What changed",
    "## How it was checked",
    "## The details, for whoever maintains this",
)
#: Each optional heading and the required heading it must come after.
OPTIONAL_AFTER = {
    "## Acceptance criteria": "## What changed",
    "## What a reviewer should push on": "## What changed",
    "## What happens next": "## What changed",
}
STATUS_LINES = ("Status:", "Needs you:", "Written by dev-org")
ISSUE_LINE = re.compile(r"^(?:Closes #\d+|Part of #\d+(?:, which stays open\.)?|No issue: \S.*)$")
#: A closing word before an issue number, which makes GitHub close that issue on
#: the merge. The same pattern as ``closing_keyword`` in
#: ``dev_org.core.delivery.messages``; this script runs without the package installed.
CLOSING = re.compile(r"(?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\b:?\s+([\w.-]+/[\w.-]+)?#[0-9]+")
#: Inline code, where GitHub reads no closing word.
CODE_SPAN = re.compile(r"(`+).+?\1")
MADE_BY = re.compile(r"^(?:- ?)?Made by: \S.*$")
DECISIONS_KEPT = re.compile(r"^\s*(?:[-*] ?)?Decisions kept: (\S.*)$")
#: A line that is only a command in backticks, with or without a list dash.
TRY_ITEM = re.compile(r"^(?:- )?`([^`]+)`$")
INTENT_MAX_WORDS = 120
#: A pull request that changes the specification names its new version (issue #1521).
SPEC_VERSION_LINE = re.compile(r"^\s*(?:[-*] ?)?Specification version: \d+\.\d+\b")
SPEC_PAGE = "dev-org-specification.md"

#: The marks a tool leaves when it signs its own work. The provenance of a
#: change is the dev-org form (Engine, Model, Session), never a tool's footer.
SIGNATURES = (
    re.compile(r"Generated with \[?Claude Code", re.IGNORECASE),
    re.compile(r"\N{ROBOT FACE}\s*Generated"),
    re.compile(r"Co-authored-by:.*\b(?:claude|copilot|codex|opencode|anthropic)\b", re.IGNORECASE),
    re.compile(r"^Claude-Session:", re.IGNORECASE | re.MULTILINE),
    re.compile(r"claude\.ai/code/session_"),
)

PATH = re.compile(r"(?<![\w.])(?:[\w.-]+/)+[\w.-]+|\b[\w-]+\.(?:py|md|toml|ya?ml|json|sh|txt|cfg|ini)\b")
#: Two plain words joined by one slash, as "before/after" or "and/or": prose, not a path.
WORD_PAIR = re.compile(r"[A-Za-z]+/[A-Za-z]+")
#: The repository whose folders make a slash-joined word a path ("src/dev_org").
ROOT = pathlib.Path(__file__).resolve().parent.parent
#: The gap between two sentences: a stop followed by space, or a line's end.
SENTENCE_GAP = re.compile(r"(?<=[.!?])[^\S\n]+|\s*\n\s*")
#: A link to an entry of the word list explains a word, so it is no jargon:
#: its address is taken out of the intent before the jargon is looked for.
VOCABULARY_LINK = re.compile(
    r"\]\((?:https://github\.com/[\w.-]+/[\w.-]+/blob/[\w.-]+/)?(?:\.\./)?(?:spec/)?vocabulary\.md(?:#[\w-]+)?\)"
)
#: A table row has a cell between two bars; a term shorter than this is noise.
MIN_CELLS = 3
SEPARATOR = re.compile(r"^\|[\s:|-]+\|$")
MIN_TERM = 3

#: Jargon in the intent, by its shape: code, a path, an issue number, a rule number.
JARGON = (
    (re.compile(r"`"), "code in backticks"),
    (PATH, "a path"),
    (re.compile(r"(?<![\w&])#\d+\b"), "an issue or pull request number"),
    (re.compile(r"\b(?:OD-[A-Z]+-\d+|[A-Z]{2,}-[RE]\d+)\b"), "a rule or example number"),
)

#: Words of the vocabulary that are plain English to any reader; the warning
#: about an unexplained term leaves them alone.
EVERYDAY = frozenset(
    {
        "operator",
        "owner",
        "organization",
        "project",
        "board",
        "card",
        "column",
        "issue",
        "children",
        "ready",
        "checks",
    }
)
VOCABULARY = pathlib.Path(__file__).parent.parent / "spec" / "vocabulary.md"


def headings(body: str) -> list[str]:
    """The level-two headings, in order."""
    return [line.rstrip() for line in body.splitlines() if line.startswith("## ")]


def section(body: str, name: str) -> str:
    """The text under one heading, up to the next level-two heading."""
    lines = body.splitlines()
    try:
        start = [line.rstrip() for line in lines].index(name)
    except ValueError:
        return ""
    out = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        out.append(line)
    return "\n".join(out).strip()


ANCHOR = re.compile(r'<a id="[^"]*"></a>')


def vocabulary_terms(path: pathlib.Path = VOCABULARY) -> list[str]:
    """The terms in the first column of the vocabulary's tables, plain everyday words left out."""
    if not path.exists():
        return []
    terms: list[str] = []
    lines = path.read_text(encoding="utf-8").splitlines()
    for at, line in enumerate(lines):
        cells = line.split("|")
        following = lines[at + 1] if at + 1 < len(lines) else ""
        # A row above the separator line is the table's own header.
        if len(cells) < MIN_CELLS or set(cells[1].strip()) <= {"-", " ", ":"} or SEPARATOR.match(following):
            continue
        # Each word carries its own link target, <a id="word"></a>, which is not prose.
        for term in ANCHOR.sub("", cells[1]).split(","):
            word = term.strip()
            # A term may carry its cross-reference anchor (<a id="slice"></a>slice):
            # the word of prose is the text after the closing tag.
            if "</a>" in word:
                word = word.rsplit("</a>", 1)[-1].strip()
            # A name in backticks is a field or a command, not a word of prose.
            if word.startswith("`"):
                continue
            if word and word.lower() not in EVERYDAY and len(word) >= MIN_TERM:
                terms.append(word)
    return terms


def _order_faults(found: list[str]) -> list[str]:
    """Missing or misplaced headings of the layout."""
    faults = [f"the heading {name!r} is missing" for name in REQUIRED if name not in found]
    present = [h for h in found if h in REQUIRED]
    if present != [h for h in REQUIRED if h in present]:
        faults.append("the headings stand out of order: " + ", ".join(present))
    for name, after in OPTIONAL_AFTER.items():
        if name in found and after in found and found.index(name) < found.index(after):
            faults.append(f"{name!r} stands before {after!r}")
    return faults


def _intent_faults(body: str, found: list[str]) -> list[str]:
    """The intent comes first, says something, and carries no jargon by its shape."""
    faults: list[str] = []
    if not found or found[0] != INTENT:
        first = found[0] if found else "no heading at all"
        faults.append(f"the body must open with {INTENT!r}; it opens with {first!r}")
    before = body.split("## ", 1)[0] if found else body
    stray = [
        line.strip()
        for line in before.splitlines()
        if line.strip() and not line.strip().startswith(STATUS_LINES) and not line.strip().startswith("<!--")
    ]
    if stray:
        faults.append(f"text stands before {INTENT!r}: {stray[0][:60]!r}")
    intent = section(body, INTENT)
    if INTENT in found and not intent:
        faults.append("the intent is empty")
    plain = VOCABULARY_LINK.sub("]", intent)
    for pattern, what in JARGON:
        match = _path_match(plain) if pattern is PATH else pattern.search(plain)
        if match:
            fault = f"the intent holds {what} ({match.group(0)!r}); keep those for the details"
            if pattern is PATH:
                fault += f", in the sentence {_sentence_at(plain, match.start())!r}"
            faults.append(fault)
    return faults


def is_word_pair(word: str, root: pathlib.Path = ROOT) -> bool:
    """Whether a slash-joined word is two plain words, as "before/after", not a path (issue #1426).

    The words of an issue's own title ("gets before/after pictures") were
    taken for a path, so every rebuilt body was refused. A word with a file
    ending, a second slash, or a first part that is a folder of the
    repository ("src/dev_org") is still a path.
    """
    word = word.rstrip(".-")  # a sentence's own full stop is no file ending
    if not WORD_PAIR.fullmatch(word):
        return False
    return not (root / word.split("/", 1)[0]).is_dir()


def _path_match(text: str) -> re.Match[str] | None:
    """The first path in ``text``, leaving plain word pairs out."""
    return next((m for m in PATH.finditer(text) if not is_word_pair(m.group(0))), None)


def _sentence_at(text: str, at: int) -> str:
    """The sentence of ``text`` that holds the character at ``at``, cut to fit one line."""
    start = 0
    for gap in SENTENCE_GAP.finditer(text):
        if gap.start() > at:
            return text[start : gap.start()].strip()[:120]
        start = gap.end()
    return text[start:].strip()[:120]


def _prose_warnings(body: str) -> list[str]:
    """Readability of the intent and what changed, and terms left unexplained."""
    warnings: list[str] = []
    intent = section(body, INTENT)
    prose = intent + "\n\n" + section(body, "## What changed")
    message = "subject\n\n" + prose
    # The word target is for a commit body; a pull request has its own cap on the intent.
    warnings.extend(x for x in readable.findings(message) if "about" not in x or "is the aim" not in x)
    words = len(intent.split())
    if words > INTENT_MAX_WORDS:
        warnings.append(f"the intent has {words} words; at most {INTENT_MAX_WORDS} keeps it a glance")
    named = []
    for term in vocabulary_terms():
        word = re.escape(term)
        used = re.search(rf"\b{word}\b", intent, re.IGNORECASE)
        # Explained once, in parentheses right after it or as a link, is enough.
        explained = re.search(rf"\b{word}\b\s*\(|\[[^\]]*\b{word}\b[^\]]*\]\(", intent, re.IGNORECASE)
        if used and not explained:
            named.append(term)
    if named:
        warnings.append(
            "the intent uses terms a newcomer may not know, unexplained: "
            + ", ".join(named[:5])
            + "; add a short explanation in parentheses or link spec/vocabulary.md"
        )
    return warnings


LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s")
SENTENCE_END = ".!?:"


def broken_lines(body: str) -> list[str]:
    """Lines that end inside a sentence while the paragraph goes on.

    GitHub shows every line break in a pull request or issue body, so a
    text wrapped at 72 or 80 characters reads as ragged lines, worst on a
    phone. A line ends where a sentence or a list item ends, never before.
    Code blocks, HTML comments, tables and headings are left alone.
    """
    found: list[str] = []
    lines = body.split("\n")
    in_code = in_comment = False
    for at, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_comment or stripped.startswith("<!--"):
            in_comment = "-->" not in stripped
            continue
        if in_code or not stripped or stripped.startswith(("#", "|")):
            continue
        following = lines[at + 1].strip() if at + 1 < len(lines) else ""
        if not following or following.startswith(("#", "|", "```", "<!--")) or LIST_ITEM.match(following):
            continue
        if stripped.rstrip(")\"'*_`]")[-1:] not in SENTENCE_END:
            found.append(stripped)
    return found


def _decision_lines(issue_body: str) -> list[str]:
    """The issue's ``## Decisions`` lines, without their list marker."""
    lines: list[str] = []
    inside = False
    for raw in issue_body.replace("\r\n", "\n").splitlines():
        stripped = raw.strip()
        if stripped.startswith("## "):
            inside = stripped == "## Decisions"
        elif inside and stripped:
            lines.append(stripped.removeprefix("- ").removeprefix("* ").strip())
    return lines


def decisions_faults(body: str, issue_body: str) -> list[str]:
    """A fault for each of the issue's decisions the PR does not say it kept (issue #1135)."""
    kept = [match.group(1) for match in map(DECISIONS_KEPT.match, body.splitlines()) if match]
    return [
        f"no 'Decisions kept: {decision}' line, though the issue decided it"
        for decision in _decision_lines(issue_body)
        if not any(decision in line for line in kept)
    ]


def try_command(issue_body: str) -> str:
    """The command under ``## How to try it``, read as ``dev_org.model.slices.slice_parser`` reads it."""
    in_code = False
    text = re.sub(r"<!--.*?-->", "", issue_body.replace("\r\n", "\n"), flags=re.DOTALL)
    for raw in section(text, "## How to try it").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_code = not in_code
        elif in_code and line:
            return line.removeprefix("$ ")
        elif match := TRY_ITEM.match(line):
            return match.group(1).strip()
    return ""


def tried_faults(body: str, issue_body: str) -> list[str]:
    """A fault when the issue names a command to try and the body does not show it run (issue #2855).

    Shown run means the command, then a code block with something it printed;
    the command may also stand first inside that block.
    """
    command = try_command(issue_body)
    if not command:
        return []
    before, found, after = section(body, "## How it was checked").partition(command)
    fences = after.split("```")
    if before.count("```") % 2:
        printed = fences[0]
    else:
        # The fence's own line may name a language, which is no output.
        printed = fences[1].partition("\n")[2] if len(fences) > 1 else ""
    if found and printed.strip():
        return []
    fault = f"the issue names a command to try, `{command}`, but '## How it was checked' does not show it run"
    return [f"{fault}: write the command, then the first lines it printed in a code block"]


def closing_faults(body: str) -> list[str]:
    """A ``closing_keyword`` fault for each line but the last with a closing word (GIT-R16).

    A line inside a fenced code block, and a word inside an inline code
    span, are left alone, because GitHub does not read them there.
    """
    lines = [line.strip() for line in body.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    found: list[str] = []
    in_code = False
    for line in lines[:-1]:
        if line.startswith(("```", "~~~")):
            in_code = not in_code
        elif not in_code and CLOSING.search(CODE_SPAN.sub("", line)):
            found.append(f"closing_keyword: only the last line may close an issue, not {line[:80]!r}")
    return found


def spec_version_faults(body: str, changed: list[str]) -> list[str]:
    """A fault when the diff touches the specification but no line names its new version."""
    if not any(path == SPEC_PAGE or path.startswith("spec/") for path in changed):
        return []
    if any(SPEC_VERSION_LINE.match(line) for line in body.splitlines()):
        return []
    return ["the pull request changes the specification but has no 'Specification version: X.Y' line"]


def faults(body: str, issue_body: str = "", changed: list[str] | None = None) -> tuple[list[str], list[str]]:
    """What blocks this body, and what only warns."""
    body = body.replace("\r\n", "\n")
    found = headings(body)
    blocking = _intent_faults(body, found) + _order_faults(found) + decisions_faults(body, issue_body)
    blocking += tried_faults(body, issue_body) + spec_version_faults(body, changed or [])
    blocking += closing_faults(body)
    if "## Risk" in found:
        blocking.append("the heading '## Risk' is not part of the layout (GIT-R13 dropped it)")
    lines = [line.strip() for line in body.splitlines()]
    if not any(ISSUE_LINE.match(line) for line in lines):
        blocking.append("no line 'Closes #N', 'Part of #N' or 'No issue: <reason>'")
    if not any(MADE_BY.match(line) for line in lines):
        blocking.append("no 'Made by: <engine>, <model>, session <id>' line in the details")
    broken = broken_lines(body)
    if broken:
        blocking.append(
            f"{len(broken)} line(s) end inside a sentence, which GitHub shows as a break; "
            f"keep each sentence or list item on one line: {broken[0][:60]!r}"
        )
    for pattern in SIGNATURES:
        match = pattern.search(body)
        if match:
            blocking.append(f"a tool's own signature: {match.group(0)!r}; the provenance is the Made by line")
    return blocking, _prose_warnings(body)


def main(argv: list[str] | None = None) -> int:
    """Print what blocks and what warns; exit 1 on a block unless --warn-only."""
    args = sys.argv[1:] if argv is None else argv
    warn_only = "--warn-only" in args
    if "--file" in args:
        body = pathlib.Path(args[args.index("--file") + 1]).read_text(encoding="utf-8")
    else:
        body = os.environ.get("PR_BODY", "")
    if "--issue-file" in args:
        issue_body = pathlib.Path(args[args.index("--issue-file") + 1]).read_text(encoding="utf-8")
    else:
        issue_body = os.environ.get("ISSUE_BODY", "")
    if "--changed-file" in args:
        changed_text = pathlib.Path(args[args.index("--changed-file") + 1]).read_text(encoding="utf-8")
    else:
        changed_text = os.environ.get("CHANGED_FILES", "")
    changed = [line.strip() for line in changed_text.splitlines() if line.strip()]
    blocking, warnings = faults(body, issue_body, changed)
    for fault in blocking:
        print(f"fault: {fault}")  # noqa: T201
    for warning in warnings:
        print(f"warning: {warning}")  # noqa: T201
    if not blocking and not warnings:
        print("The body follows the layout.")  # noqa: T201
    return 1 if blocking and not warn_only else 0


if __name__ == "__main__":
    sys.exit(main())
