"""Check a documentation criterion by the text the branch adds (t-GH-989).

A criterion that asks for a documentation or specification change has no
test to prove it. When it names a document and the text that document must
hold -- a section, a heading or a rule's name -- the branch's own diff is the
proof: the criterion is met when the branch adds that text to that file.
Judging whether the prose is good stays out of scope.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.model.board.lifecycle import CriterionEvidence

if TYPE_CHECKING:
    from collections.abc import Callable

DOC_SUFFIXES = (".md", ".rst", ".txt", ".adoc")
_QUOTED = re.compile(r"`([^`]+)`|\"([^\"]+)\"|“([^”]+)”")
_RULE_NAME = re.compile(r"\b[A-Z]{2,}-[A-Z]*\d+[a-z]?\b")
_FILE = re.compile(r"[\w./-]+\.(?:md|rst|txt|adoc)\b")
_ASKS_FOR_TEST = re.compile(
    r"\b(?:a|an|one)\s+(?:[\w-]+\s+)?test\b(?!\s+suite)|\btests/\S+\.py\b", re.IGNORECASE
)


@dataclass(frozen=True)
class DocTarget:
    """The documents a criterion names and the texts they must hold."""

    files: tuple[str, ...]
    texts: tuple[str, ...]


def _is_doc_file(token: str) -> bool:
    return token.lower().endswith(DOC_SUFFIXES) and " " not in token


def _quoted_phrases(text: str) -> list[str]:
    """Every phrase in quotation marks, in order, without the blank ones.

    Each kind of quotation mark has its own group in the pattern and only one
    of them matches, so joining the groups gives the phrase.
    """
    phrases = ("".join(groups).strip() for groups in _QUOTED.findall(text))
    return [phrase for phrase in phrases if phrase]


def _each_once(names: list[str]) -> tuple[str, ...]:
    """The names in the order they first appear, without repeats."""
    return tuple(dict.fromkeys(names))


def doc_target(text: str) -> DocTarget | None:
    """The document and text a criterion names, or None for any other criterion.

    A file is a path ending in a documentation suffix; a text is a quoted
    phrase that is not itself a path, or a rule's name such as ``GIT-R14``.
    A criterion naming no document, or no text, is not a documentation one.
    """
    quoted = _quoted_phrases(text)
    files = _each_once([phrase for phrase in quoted if _is_doc_file(phrase)] + _FILE.findall(text))
    texts = _each_once([phrase for phrase in quoted if not _is_doc_file(phrase)] + _RULE_NAME.findall(text))
    if not files or not texts:
        return None
    return DocTarget(files=files, texts=texts)


def added_lines(diff: str) -> str:
    """The lines a unified diff adds, joined, without the ``+++`` header."""
    return "\n".join(
        line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")
    )


def _normal(value: str) -> str:
    return " ".join(value.split()).casefold()


def doc_evidence(
    target: DocTarget,
    n: int,
    text: str,
    *,
    diff_of: Callable[[str], str],
    local_checks_passed: bool,
) -> CriterionEvidence:
    """The evidence line for a documentation criterion, read from the branch's diff.

    ``diff_of`` returns the branch's diff of one file. Every named text must
    stand among the lines the branch adds to one of the named files.
    """
    added = {path: _normal(added_lines(diff_of(path))) for path in target.files}
    found: list[str] = []
    for phrase in target.texts:
        hit = next((path for path, lines in added.items() if _normal(phrase) in lines), None)
        if hit is None:
            files = ", ".join(f"`{path}`" for path in target.files)
            return CriterionEvidence(n=n, text=text, evidence=f"Not met: {files} gains no `{phrase}`.")
        found.append(f"`{hit}` adds `{phrase}`")
    shown = "; ".join(found)
    if not local_checks_passed:
        return CriterionEvidence(n=n, text=text, evidence=f"Claimed: {shown}; the checks did not pass.")
    return CriterionEvidence(n=n, text=text, evidence=f"Checked: {shown}.")


def branch_diff_reader(git: Callable[..., str], branch: str) -> Callable[[str], str]:
    """Read the branch's diff of one file against main; empty when git cannot.

    ``git`` runs git in the delivery's tree and raises a ``RuntimeError`` on
    failure, as the delivery runner's own does.
    """

    def diff_of(path: str) -> str:
        try:
            base = "origin/main" if git("remote").strip() else "main"
            return git("diff", "--unified=0", f"{base}...{branch}", "--", path)
        except RuntimeError:
            return ""

    return diff_of


def branch_file_reader(git: Callable[..., str], branch: str) -> Callable[[str], str | None]:
    """Read one file as the branch head holds it; None when the head has none (t-GH-1265)."""

    def read_file(path: str) -> str | None:
        try:
            return git("show", f"{branch}:{path}")
        except RuntimeError:
            return None

    return read_file


def asks_for_test(text: str) -> bool:
    """Whether a criterion asks for a test, which then judges it (t-GH-2298)."""
    return _ASKS_FOR_TEST.search(text) is not None


def main_file_reader(git: Callable[..., str]) -> Callable[[str], bool]:
    """Whether main holds one file; False when git cannot tell (t-GH-2298)."""

    def on_main(path: str) -> bool:
        try:
            base = "origin/main" if git("remote").strip() else "main"
            git("cat-file", "-e", f"{base}:{path}")
        except RuntimeError:
            return False
        return True

    return on_main


def known_documents(
    target: DocTarget,
    expected: tuple[str, ...],
    on_main: Callable[[str], bool],
) -> DocTarget | None:
    """The target narrowed to the documents the issue expects or main holds.

    A name that is neither is an example, such as ``HISTORY.txt`` in a
    criterion about changelog names, and never a document to change.
    """
    files = tuple(path for path in target.files if path in expected or on_main(path))
    if not files:
        return None
    return DocTarget(files=files, texts=target.texts)


def with_doc_evidence(
    evidence: CriterionEvidence,
    *,
    git: Callable[..., str],
    branch: str,
    passed: bool,
    expected: tuple[str, ...] = (),
) -> CriterionEvidence:
    """Prefer the document's text over a missing test for a documentation criterion.

    A criterion its test already checks keeps that line; so does a
    criterion that asks for a test, and any criterion naming no document
    and text. A document counts only when it is among the issue's
    ``expected`` files or on main. Otherwise the branch's diff decides,
    and its line names the file and the text. ``passed`` says the local
    checks passed as a whole.
    """
    target = doc_target(evidence.text)
    if evidence.ticked or target is None or asks_for_test(evidence.text):
        return evidence
    target = known_documents(target, expected, main_file_reader(git))
    if target is None:
        return evidence
    diff_of = branch_diff_reader(git, branch)
    return doc_evidence(target, evidence.n, evidence.text, diff_of=diff_of, local_checks_passed=passed)
