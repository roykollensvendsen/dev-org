"""Check a documentation criterion by the text its branch adds (issue #989).

A criterion that asks for a documentation or specification change has no
test to name, so the test-based evidence line (GIT-R14) can never read
``Checked``. When a criterion names a document file and the text it must
hold -- a section, a heading or a rule's name -- it counts as met when the
branch's diff adds a line to that file holding that text. Whether the
prose is good is not judged here.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.core.lifecycle import CriterionEvidence

if TYPE_CHECKING:
    from collections.abc import Callable

#: The file kinds a documentation criterion may name.
DOC_SUFFIXES = (".md", ".markdown", ".rst", ".txt", ".adoc")

_QUOTED = re.compile(r"`([^`]+)`|\"([^\"]+)\"|“([^”]+)”")
_PATH = re.compile(
    r"(?<![\w/.-])([\w./-]+(?:" + "|".join(re.escape(s) for s in DOC_SUFFIXES) + r"))(?![\w-])"
)
_RULE = re.compile(r"\b([A-Z][A-Z0-9]*-[A-Z]*\d+[a-z]?)\b")


def doc_target(text: str) -> tuple[str, str] | None:
    """The document file and the text a criterion asks it to hold, or None.

    The file is the first path ending in a document suffix. The text is the
    first quoted or backticked phrase that is not that path, or else the
    first rule name such as ``GIT-R14``. A criterion naming no document
    file, or no text for it, is not a documentation criterion.
    """
    path_match = _PATH.search(text)
    if path_match is None:
        return None
    path = path_match.group(1)
    for match in _QUOTED.finditer(text):
        phrase = next(group for group in match.groups() if group is not None).strip()
        if phrase and phrase != path and not phrase.endswith(DOC_SUFFIXES):
            return path, phrase
    rule = _RULE.search(text)
    if rule is not None:
        return path, rule.group(1)
    return None


def diff_adds_text(diff: str, needle: str) -> bool:
    """Whether a unified diff adds a line holding ``needle``."""
    return any(
        line.startswith("+") and not line.startswith("+++") and needle in line for line in diff.splitlines()
    )


def doc_criterion_or(
    tested: CriterionEvidence,
    branch_diff: Callable[[str, str], str],
    branch: str,
    *,
    checks_passed: bool,
) -> CriterionEvidence:
    """Keep a ticked test line; otherwise check a documentation criterion by its text.

    ``tested`` is the line the named test gave. A criterion already
    ``Checked`` by its test, or one naming no document text, keeps that
    line. Otherwise ``branch_diff(branch, path)`` returns the branch's diff
    of that file and the line says which file and text were found or missing.
    """
    target = None if tested.ticked else doc_target(tested.text)
    if target is None:
        return tested
    path, needle = target
    if not diff_adds_text(branch_diff(branch, path), needle):
        line = f"Not met: the branch adds no `{needle}` to `{path}`."
    elif not checks_passed:
        line = f"Claimed: the branch adds `{needle}` to `{path}`; the checks did not pass."
    else:
        line = f"Checked: the branch adds `{needle}` to `{path}`."
    return CriterionEvidence(n=tested.n, text=tested.text, evidence=line)
