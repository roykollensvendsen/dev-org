"""``dev-org show``: one issue, every board-owned field (BOARD-R41).

``dev_org.core.board.issues.show`` builds the ``dev-org.issue.v1`` object's board-owned
fields: ``type``, ``labels``, ``priority``, ``epic``, ``milestone``,
``closed_as``, ``marked_ready``, ``form``, ``board``, ``proposed`` and
``children``. A fact that cannot be known is ``null``; an empty list is
``[]``; on an epic ``form`` is ``null`` because the parser reads no epic.
The common fields (``schema``, ``project``, ``read_at``, ``title``,
``state``, ``line``) are owned by the command-line page. These tests pin
BOARD-R41's table with a board double, in the pattern of ``test_approve.py``.
"""

from __future__ import annotations

from dev_org.core.board.issues.pull_request import (
    PullRequestGitHub,
    PullRequestRecord,
    check_object,
    merge_object,
    pull_request_object,
)
from dev_org.core.board.issues.show import SCHEMA, show_object
from dev_org.core.plan.spec.epic import CAP


def _issue(
    *,
    labels: list[str] | None = None,
    body: str = "",
    milestone: str | None = None,
    state: str = "open",
    closed_as: str | None = None,
) -> dict[str, object]:
    """One issue row as the board read it."""
    return {
        "external_id": "13",
        "title": "Prices show two decimals everywhere",
        "labels": labels or [],
        "body": body,
        "milestone": milestone,
        "state": state,
        "closed_as": closed_as,
    }


BODY = (
    "Part of epic #10\n"
    "Short name: prices\n"
    "## Why\n\nNeeded.\n\n"
    "## Acceptance criteria\n\n"
    "- [ ] Every price shows two decimals.\n"
    "- [ ] A whole amount shows two zeros.\n\n"
    "## Expected files\n\n"
    "- shop/money.py\n"
    "- shop/templates/product.html\n\n"
    "## Depends on\n\n- nothing\n"
)


def test_show_object_carries_every_board_owned_field():
    row = _issue(
        labels=["type:delivery", "prio:2", "ready"],
        body=BODY,
        milestone="Iteration 1",
    )
    obj = show_object(row, issue=13, rows=[])
    assert obj["schema"] == SCHEMA
    assert obj["issue"] == 13
    assert obj["type"] == "delivery"
    assert obj["labels"] == sorted(["type:delivery", "prio:2", "ready"])
    assert obj["priority"] == 2
    assert obj["epic"] == 10  # the first-line epic line
    assert obj["milestone"] == "Iteration 1"
    assert obj["closed_as"] is None  # open
    assert obj["marked_ready"] is True
    assert obj["proposed"] is None  # no split comment
    assert obj["children"] is None  # a delivery has no children
    assert obj["board"] is None  # no project-board answer read


def test_form_holds_criteria_files_and_depends_on():
    row = _issue(labels=["type:delivery", "prio:1"], body=BODY)
    form = show_object(row, issue=13, rows=[])["form"]
    assert form["faults"] == []
    assert form["notes"] == []
    assert form["depends_on"] == []
    assert form["expected_files"] == ["shop/money.py", "shop/templates/product.html"]
    criteria = form["criteria"]
    assert [c["n"] for c in criteria] == [1, 2]
    assert all(c["ticked"] is False for c in criteria)
    assert criteria[0]["text"] == "Every price shows two decimals."


def test_priority_is_null_when_no_prio_label_stands():
    row = _issue(labels=["type:delivery"], body=BODY)
    obj = show_object(row, issue=13, rows=[])
    assert obj["priority"] is None


def test_type_is_null_with_no_type_or_both_types():
    neither = show_object(_issue(labels=["prio:1"], body=BODY), issue=13, rows=[])
    assert neither["type"] is None
    both = show_object(_issue(labels=["type:delivery", "type:epic"], body=BODY), issue=13, rows=[])
    assert both["type"] is None


def test_form_is_null_on_an_epic():
    row = _issue(labels=["type:epic"], body="## Outcome\n\nx\n")
    obj = show_object(row, issue=10, rows=[])
    assert obj["type"] == "epic"
    assert obj["form"] is None
    assert obj["marked_ready"] is False  # an epic has no ready (BOARD-R32)


def test_children_are_null_on_a_delivery():
    row = _issue(labels=["type:delivery"], body=BODY)
    obj = show_object(
        row,
        issue=13,
        rows=[],
    )
    assert obj["children"] is None


def test_children_on_an_epic_carry_counts_and_issue_list_in_number_order():
    rows = [
        {
            "external_id": "11",
            "title": "The cart total includes shipping",
            "body": "Part of epic #10\n## Why\n",
            "closed_as": "completed",
        },
        {
            "external_id": "12",
            "title": "An empty cart",
            "body": "Part of epic #10\n## Why\n",
            "closed_as": None,
        },
        # another epic's issue is not a child of #10
        {
            "external_id": "20",
            "title": "other epic",
            "body": "Part of epic #19\n## Why\n",
            "closed_as": None,
        },
    ]
    row = _issue(labels=["type:epic"], body="## Outcome\n\nx\n", state="open")
    obj = show_object(row, issue=10, rows=rows)
    children = obj["children"]
    assert children["done"] == 1
    assert children["total"] == 2
    assert children["open"] == 1
    assert children["cap"] == CAP
    assert children["issues"] == [
        {"issue": 11, "title": "The cart total includes shipping", "done": True},
        {"issue": 12, "title": "An empty cart", "done": False},
    ]


def test_closed_as_is_completed_or_not_planned():
    completed = show_object(
        _issue(labels=["type:delivery"], body=BODY, state="closed", closed_as="completed"),
        issue=13,
        rows=[],
    )
    assert completed["closed_as"] == "completed"
    not_planned = show_object(
        _issue(labels=["type:delivery"], body=BODY, state="closed", closed_as="not_planned"),
        issue=13,
        rows=[],
    )
    assert not_planned["closed_as"] == "not_planned"


def test_milestone_is_null_when_none_stands():
    row = _issue(labels=["type:delivery"], body=BODY, milestone=None)
    obj = show_object(row, issue=13, rows=[])
    assert obj["milestone"] is None


def test_board_object_comes_from_a_board_answer():
    row = _issue(labels=["type:delivery"], body=BODY)
    obj = show_object(
        row,
        issue=13,
        rows=[],
        board_answer={"column": "Running", "now": "● running since 09:21, attempt 1", "in_step": True},
    )
    assert obj["board"] == {
        "column": "Running",
        "now": "● running since 09:21, attempt 1",
        "in_step": True,
    }


def test_proposed_is_null_without_a_split_comment():
    obj = show_object(_issue(labels=["type:delivery"], body=BODY), issue=13, rows=[])
    assert obj["proposed"] is None
    # The caller may pass the parsed split proposal; then it stands.
    with_proposal = show_object(
        _issue(labels=["type:delivery"], body=BODY),
        issue=13,
        rows=[],
        proposed={"kind": "split", "read_first": "dev-org show 16", "answer_with": "dev-org approve 16"},
    )
    assert with_proposal["proposed"]["kind"] == "split"


# -- the pull request object that show --json carries (GIT-R26) ---------------


def test_pull_request_object_git_ok_carries_github_and_own_fields():
    """GIT-E16: a read pull request names who opened and how it merged.

    The GitHub-read fields (``author``, ``draft``, ``labels``, ``checks``,
    ``merge``) and dev-org's own record (``number``, ``issue``, ``maker``,
    ``commits``) land on one ``dev-org.pull-request.v1`` object.
    """
    obj = pull_request_object(
        record=PullRequestRecord(
            number=21,
            issue=11,
            read_at="2026-12-02T08:31:00Z",
            maker="dev-org",
            title="feat: Add shipping to the cart total",
            branch="devorg/11-cart-total-shipping",
            protected=[],
            outcome="complete",
            last_line="closes",
        ),
        github=PullRequestGitHub(
            status="ok",
            author="dev-org-app[bot]",
            draft=False,
            labels=[],
            checks=check_object(state="passed", passed=6, total=6, duration_s=462, failed=[]),
            merge=merge_object(
                state="merged",
                at="2026-12-02T08:20:02Z",
                by="dev-org",
                method="rebase",
                rule="green_complete_unprotected",
                approved_by=None,
            ),
        ),
    )

    assert obj["schema"] == "dev-org.pull-request.v1"
    assert obj["number"] == 21
    assert obj["issue"] == 11
    assert obj["maker"] == "dev-org"
    assert obj["author"] == "dev-org-app[bot]"
    assert obj["merge"]["state"] == "merged"
    assert obj["merge"]["method"] == "rebase"
    assert obj["merge"]["rule"] == "green_complete_unprotected"
    assert obj["merge"]["approved_by"] is None
    assert obj["checks"]["state"] == "passed"
    assert obj["checks"]["total"] == 6


def test_pull_request_object_git_unreachable_reads_null_or_unknown():
    """GIT-E17: unreadable GitHub facts are null/unknown, never 0/false/[].

    When GitHub has not answered, ``author``, ``draft``, ``labels`` and
    ``checks``/``merge`` read ``null`` or ``unknown`` — never its defaults —
    so a program can tell "not known" from "no" (GIT-R26).
    """
    obj = pull_request_object(
        record=PullRequestRecord(number=22, issue=12, read_at="2026-12-02T08:31:00Z"),
        github=PullRequestGitHub(status="unreachable"),
    )

    assert obj["github"] == "unreachable"
    assert obj["author"] is None
    assert obj["draft"] is None
    assert obj["labels"] is None
    assert obj["checks"]["state"] == "unknown"
    assert obj["checks"]["passed"] is None
    assert obj["merge"]["state"] == "unknown"
    assert obj["merge"]["at"] is None
    # A fact dev-org itself does not hold is never an empty placeholder either.
    assert obj["protected"] is None
    assert obj["outcome"] is None
    assert obj["maker"] == "other"  # dev-org did not say it opened this one
