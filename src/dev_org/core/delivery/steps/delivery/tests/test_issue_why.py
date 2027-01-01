"""The intent read from an issue, in the cases the delivery tests leave out (issue #2406).

``src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py`` covers bootstrap comments, slice metadata
with a
``## Why`` heading, and an empty body. These tests pin the rest: an empty
``## Why`` section, a body of only comments and metadata, and an issue with
no title at all.
"""

from __future__ import annotations

from dev_org.core.delivery.steps.delivery.issue_text import issue_why


def test_an_empty_why_section_falls_through_to_the_first_real_paragraph() -> None:
    body = "## Why\n\n## Acceptance criteria\n\n- [ ] The report names the attempt."
    issue: dict[str, object] = {"title": "Name the attempt", "body": body}
    assert issue_why(issue) == "- [ ] The report names the attempt."


def test_a_body_of_only_comments_and_metadata_falls_back_to_the_title() -> None:
    body = "<!-- dev-org-bootstrap -->\n\nPart of epic #1608\nShort name: intent\n\n## Why"
    issue: dict[str, object] = {"title": "Read the intent in small steps", "body": body}
    assert issue_why(issue) == "Read the intent in small steps"


def test_an_issue_without_a_title_gives_the_generic_intent() -> None:
    assert issue_why({"body": ""}) == "Deliver the requested change."
    assert issue_why({"title": None, "body": "<!-- only a comment -->"}) == "Deliver the requested change."
