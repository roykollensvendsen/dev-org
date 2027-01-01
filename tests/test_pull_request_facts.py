"""``dev-org.pull-request.v1`` groups its facts by who owns them (GIT-R26).

``pull_request_object`` takes the pull-request facts in two frozen objects:
``PullRequestRecord`` holds dev-org's own record and ``PullRequestGitHub``
the facts GitHub owns (``author``, ``draft``, ``labels``, ``checks``,
``merge``, and the GitHub status). These tests pin the not-known values a
program reads when a document is built without any GitHub facts, and that
dev-org's own facts are kept even then.
"""

from __future__ import annotations

from dev_org.core.board.issues.pull_request import PullRequestRecord, pull_request_object


def test_without_github_facts_github_owned_fields_read_not_known():
    """GIT-E17: unreadable GitHub facts are null/unknown, never 0/false/[].

    An object built with dev-org's own record alone — no GitHub facts — lets
    each GitHub-owned field read its not-known value exactly as today:
    ``author``, ``draft`` and ``labels`` ``null``, ``checks``/``merge``
    ``unknown``, and the GitHub status ``unreachable``. dev-org's own record
    is kept.
    """
    obj = pull_request_object(
        record=PullRequestRecord(
            number=22,
            issue=12,
            read_at="2026-12-02T08:31:00Z",
            maker="dev-org",
            title="feat: Add shipping to the cart total",
            branch="devorg/12-cart-total-shipping",
            protected=[],
            outcome="complete",
            last_line="closes",
        ),
    )

    # GitHub-owned facts read not-known, never a placeholder.
    assert obj["github"] == "unreachable"
    assert obj["author"] is None
    assert obj["draft"] is None
    assert obj["labels"] is None
    assert obj["checks"]["state"] == "unknown"
    assert obj["checks"]["passed"] is None
    assert obj["merge"]["state"] == "unknown"
    assert obj["merge"]["at"] is None

    # dev-org's own record stays known.
    assert obj["number"] == 22
    assert obj["issue"] == 12
    assert obj["read_at"] == "2026-12-02T08:31:00Z"
    assert obj["maker"] == "dev-org"
    assert obj["title"] == "feat: Add shipping to the cart total"
    assert obj["branch"] == "devorg/12-cart-total-shipping"
    assert obj["protected"] == []
    assert obj["outcome"] == "complete"
    assert obj["last_line"] == "closes"


def test_document_keeps_every_field_in_the_same_order():
    """GIT-R26: the emitted keys and their order are fixed for a program."""
    obj = pull_request_object(
        record=PullRequestRecord(number=1, issue=2, read_at="2026-12-02T08:31:00Z"),
    )
    assert list(obj) == [
        "schema",
        "read_at",
        "github",
        "number",
        "issue",
        "opened_at",
        "title",
        "branch",
        "maker",
        "author",
        "protected",
        "outcome",
        "draft",
        "labels",
        "last_line",
        "needs_you",
        "criteria",
        "local_checks",
        "checks",
        "merge",
        "commits",
    ]
    assert obj["schema"] == "dev-org.pull-request.v1"
