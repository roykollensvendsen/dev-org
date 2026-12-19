"""The Why of an issue: the intent a delivery's brief and PR body quote.

An issue body is the client's stated desire. These functions pick the
paragraph that says why the change is wanted, skipping HTML comments, slice
metadata and section headings, and fall back to the title when the body
says nothing.
"""

from __future__ import annotations


def issue_why(issue: dict[str, object]) -> str:
    """The delivery's intent, from the issue's own mandate.

    The issue body is the client's stated desire; the first meaningful
    paragraph is the why. HTML comments (such as the ``dev-org-bootstrap``
    marker) and blank lines are skipped, so the actual mandate is shown,
    never a comment or nothing. Two issue-writing conventions are handled
    explicitly so the intent survives them: a body that begins with slice
    metadata (``Part of epic #N`` / ``Short name: ...`` on their own lines,
    as the epic's split issues carry) skips those lines instead of showing
    them as the why; and when the body has a ``## Why`` heading, the first
    paragraph under it is the intent, even when the heading sits below a
    metadata block. A body with no meaningful paragraph falls back to the
    title, never to an invented reason.
    """
    body = str(issue.get("body") or "").strip()
    if not body:
        return str(issue.get("title") or "Deliver the requested change.")

    paragraphs = body.split("\n\n")
    # The intent under an explicit "## Why" heading wins: scan forward from
    # that heading and use the first real paragraph before the next section.
    for index, paragraph in enumerate(paragraphs):
        if _strip_comments(paragraph).strip().lower().startswith("## why"):
            for later in paragraphs[index + 1 :]:
                if _is_section(later):
                    break
                candidate = _real_why_text(later)
                if candidate:
                    return candidate
    # No heading: the first real paragraph that mentions the work is it,
    # skipping the slice metadata that opens split issues.
    for paragraph in paragraphs:
        candidate = _real_why_text(paragraph)
        if candidate:
            return candidate
    return str(issue.get("title") or "Deliver the requested change.")


def _real_why_text(paragraph: str) -> str:
    """The mandate text a paragraph carries, or empty for metadata/sections.

    A line names the project only when it is a plain sentence: the slice
    header (``Part of epic #N``), the ``Short name`` line, and section
    headings say nothing about the change itself, so they are skipped.
    """
    meaningful = [
        line.strip()
        for line in _strip_comments(paragraph).strip().splitlines()
        if line.strip()
        and not line.strip().startswith("#")
        and not line.strip().lower().startswith("part of epic")
        and not line.strip().lower().startswith("short name")
    ]
    return " ".join(meaningful).strip()


def _is_section(paragraph: str) -> bool:
    """Whether a paragraph is a markdown heading (a section boundary)."""
    return _strip_comments(paragraph).strip().startswith("#")


def _strip_comments(paragraph: str) -> str:
    """Remove HTML comments (``<!-- ... -->``) from a paragraph."""
    cleaned = paragraph
    while "<!--" in cleaned and "-->" in cleaned:
        start = cleaned.index("<!--")
        end = cleaned.index("-->", start) + 3
        cleaned = cleaned[:start] + cleaned[end:]
    return cleaned
