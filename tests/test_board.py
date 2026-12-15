"""Board selection: the next clear, eligible issue (the loop's choice).

src/dev_org/core/board.py chooses the next delivery from the open issues:
a delivery (not an epic), no open PR/branch, no human decision needed, and
the highest priority first. These tests pin the selection rules so the
loop cannot be silently widened.
"""

from __future__ import annotations

import dev_org.core.board as board_module
from dev_org.core.board import (
    AttemptText,
    BoardIssue,
    actual_files,
    claimed_files,
    declared_files,
    edit_notice,
    effective_priority,
    eligible,
    expected_files,
    files_overlap,
    has_expected_files,
    inherited_priorities,
    overlap_partners,
    pick,
    priority_of,
    select,
    set_actual_files,
    slice_reasons,
    wait_reasons,
)


def issue(number: str, **kwargs: object) -> BoardIssue:
    """A board issue with the given fields, defaults for the rest.

    The ``ready`` label and an expected-files body are always present, so a
    run-of-the-mill delivery is eligible and a test that pins another gate
    (an epic, an open PR) still reaches that gate. A test that wants to show
    the ``ready`` gate builds a ``BoardIssue`` without it directly. A
    ``blocked_by`` kwarg (an open dependency) is carried as the resolved
    ``## Depends on`` state ``open``, matching how the caller feeds the
    selector the resolved board states.
    """
    labels = frozenset(kwargs.get("labels", ())) | {"ready"}  # type: ignore[arg-type]
    dependencies = kwargs.get("dependencies", {})  # type: ignore[arg-type]
    merged = dict(dependencies) if isinstance(dependencies, dict) else {}
    for number_str in kwargs.get("blocked_by", ()):  # type: ignore[arg-type]
        merged[str(number_str)] = "open"
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=labels,
        has_open_pr=bool(kwargs.get("has_open_pr", False)),
        has_branch=bool(kwargs.get("has_branch", False)),
        body=str(kwargs.get("body", "## Expected files\n- src/x.py\n")),
        dependencies=merged,
    )


def test_an_epic_is_not_eligible():
    result = eligible(issue("1", labels=("type:epic",)))
    assert result is not None
    assert "epic" in result


def test_an_issue_with_an_open_pr_is_not_eligible():
    result = eligible(issue("2", has_open_pr=True))
    assert result is not None
    assert "PR" in result


def test_a_policy_change_needs_a_human_decision():
    result = eligible(issue("3", labels=("area:policy",)))
    assert result is not None
    assert "human" in result


def test_a_plain_delivery_is_eligible():
    assert eligible(issue("4", labels=("type:delivery",))) is None


def test_a_delivery_without_the_ready_label_is_not_eligible():
    """Selection reads the ``ready`` label, not the Projects board (t-GH-259)."""
    plain = BoardIssue(external_id="5", title="x", body="## Expected files\n- src/x.py\n")
    result = eligible(plain)
    assert result is not None
    assert "ready" in result


def test_an_issue_blocked_by_an_open_dependency_is_not_eligible():
    """An open ``## Depends on`` dependency holds the issue back (t-GH-259)."""
    result = eligible(issue("6", blocked_by=("12", "4")))
    assert result is not None
    assert "blocked" in result
    assert "#4" in result


def test_a_ready_issue_without_expected_files_is_not_eligible():
    """A ready issue must name its expected files in the body (t-GH-259)."""
    result = eligible(issue("7", body="No expected files here."))
    assert result is not None
    assert "expected files" in result


def test_a_ready_issue_with_an_empty_expected_files_list_is_not_eligible():
    result = eligible(issue("8", body="## Expected files\n"))
    assert result is not None
    assert "expected files" in result


def test_a_blocked_by_line_in_prose_changes_nothing():
    """Only the ``## Depends on`` list is an edge; a prose line is not read.

    The board's only dependency edges come from an issue's ``## Depends on``
    list (BOARD-R4). A ``Blocked by #N`` line elsewhere in the body is a
    fault when it stands in a section, and never an edge: the issue still
    waits when its ``## Depends on`` names an open issue, and does not when
    the sentence merely mentions a number.
    """
    held = issue("6", blocked_by=("12",))
    assert eligible(held) is not None  # the resolved ## Depends on holds it

    prose_only = issue("7", body="## Expected files\n- src/x.py\nBlocked by #12 here.\n")
    assert eligible(prose_only) is None  # the prose line changes nothing


def test_parse_blocked_by_is_gone():
    """The legacy ``parse_blocked_by`` reader no longer exists (t-GH-665)."""
    assert not hasattr(board_module, "parse_blocked_by")


def test_has_expected_files_requires_at_least_one_bullet():
    assert has_expected_files("## Expected files\n- src/board.py\n- tests/test_board.py\n") is True
    assert has_expected_files("Expected files:\n- src/board.py\n") is True
    assert has_expected_files("## Expected files\n") is False
    assert has_expected_files("A body with no listing.") is False


def test_expected_files_returns_the_declared_names():
    assert expected_files("## Expected files\n- src/board.py\n- tests/test_board.py\n") == frozenset(
        {"src/board.py", "tests/test_board.py"}
    )
    assert expected_files("Expected files:\n- src/board.py\n") == frozenset({"src/board.py"})
    assert expected_files("## Expected files\n") == frozenset()
    assert expected_files("A body with no listing.") == frozenset()


def test_select_skips_a_candidate_whose_files_overlap_running_work():
    """A candidate touching a running delivery's files is left for later.

    The interference gate (issue #335): two deliveries must not touch the
    same file concurrently. The highest-priority candidate is skipped when
    its expected files overlap one of the running sets, and the next
    non-overlapping eligible issue wins instead.
    """
    board = [
        issue("40", labels=("prio:1",), body="## Expected files\n- src/board.py\n"),
        issue("41", labels=("prio:2",), body="## Expected files\n- tests/test_board.py\n"),
    ]
    chosen = select(board, running_files=[frozenset({"src/board.py"})])
    assert chosen is not None
    assert chosen.external_id == "41"  # #40 overlaps the running delivery


def test_select_ignores_running_files_when_none_are_given():
    """Without running work the selection is unchanged (backward compatible)."""
    board = [issue("50", labels=("prio:1",), body="## Expected files\n- src/board.py\n")]
    chosen = select(board)
    assert chosen is not None
    assert chosen.external_id == "50"


def test_select_returns_none_when_every_candidate_overlaps_running_work():
    """With no non-overlapping candidate the selection says so explicitly."""
    board = [
        issue("60", labels=("prio:1",), body="## Expected files\n- src/board.py\n"),
        issue("61", labels=("prio:1",), body="## Expected files\n- src/delivery.py\n"),
    ]
    chosen = select(board, running_files=[frozenset({"src/board.py", "src/delivery.py"})])
    assert chosen is None


def test_select_picks_the_highest_priority_eligible_issue():
    board = [
        issue("10", labels=("prio:3",)),
        issue("11", labels=("prio:1",)),  # highest priority wins
        issue("12", labels=("type:epic",)),  # not eligible
        issue("13", has_open_pr=True),  # not eligible
    ]
    chosen = select(board)
    assert chosen is not None
    assert chosen.external_id == "11"


def test_select_fills_a_priority_hole_when_the_highest_band_is_blocked():
    """Work-conserving selection (A87): a blocked high band releases the next.

    A prio:1 issue blocked by an open dependency must not stop the loop: the
    highest *eligible* issue is picked. When the dependency itself is on the
    board it inherits the prio:1 and runs first (AC6); when it is not, an
    unblocked lower issue is delivered while the prio:1 waits.
    """
    board = [
        issue("30", labels=("prio:1",), blocked_by=("40",)),  # depends on #40 (open)
        issue("31", labels=("prio:3",)),  # unblocked, lower band
        issue("40", labels=("prio:3",)),  # the open dependency itself
    ]
    chosen = select(board)
    assert chosen is not None
    assert chosen.external_id == "40"  # the dependency inherits prio:1 (AC6)

    board_without_dependency = [
        issue("30", labels=("prio:1",), blocked_by=("40",)),  # #40 is not on the board
        issue("31", labels=("prio:3",)),  # unblocked, lower band
    ]
    chosen = select(board_without_dependency)
    assert chosen is not None
    assert chosen.external_id == "31"  # hole filled: never idle behind the block


def test_select_fills_a_priority_hole_when_the_highest_band_overlaps():
    """Work-conserving selection with interference (A87 + #339).

    The same filling applies when the highest band is blocked by file
    overlap with a running delivery instead of a dependency: the highest
    eligible non-overlapping issue is picked.
    """
    board = [
        issue("50", labels=("prio:1",), body="## Expected files\n- src/board.py\n"),
        issue("51", labels=("prio:2",), body="## Expected files\n- tests/test_board.py\n"),
    ]
    chosen = select(board, running_files=[frozenset({"src/board.py"})])
    assert chosen is not None
    assert chosen.external_id == "51"


def test_select_returns_none_when_nothing_is_eligible():
    board = [issue("20", labels=("type:epic",)), issue("21", has_open_pr=True)]
    assert select(board) is None


def test_select_breaks_a_tie_by_number_not_text():
    """Within a band, the lower number wins — "10" must not sort before "9".

    The tie-break compares the external id as a number, not as text: a text
    comparison sorts "10" before "9", which would pick issue 10 over issue 9
    and break the handover's creation order (HANDOVER §0.3, issue #254).
    """
    board = [issue("10", labels=("prio:1",)), issue("9", labels=("prio:1",))]
    chosen = select(board)
    assert chosen is not None
    assert chosen.external_id == "9"


def test_select_defaults_priority_when_no_label():
    board = [
        issue("30", labels=("type:delivery",)),
        issue("31", labels=("prio:1",)),
    ]
    chosen = select(board)
    assert chosen is not None
    assert chosen.external_id == "31"  # explicit prio:1 beats the default


def test_priority_of_reads_the_label_and_defaults_to_nine():
    assert priority_of(issue("1", labels=("prio:2",))) == 2
    assert priority_of(issue("2", labels=("type:delivery",))) == 9
    assert priority_of(issue("3", labels=("prio:banana",))) == 9  # malformed defaults


def test_eligible_is_the_first_wait_reason_so_they_cannot_drift():
    """The selection and the report share one gate list (AC3).

    `eligible` is defined as the first element of `wait_reasons`, so a gate
    added to the report is automatically enforced by the selection, and a
    report that says nothing missing means the selection will pick it.
    """
    blocked = issue("7", blocked_by=("9",))
    assert wait_reasons(blocked)[0] == eligible(blocked)
    assert eligible(issue("8", labels=("type:delivery",))) is None
    assert wait_reasons(issue("8", labels=("type:delivery",))) == []


def test_wait_reasons_names_every_gate_the_operator_cares_about():
    """AC3: priority, dependency, interference, PR/branch, human decision.

    One report lists every reason the issue waits, so the operator sees why
    with one command instead of reading the board.
    """
    peer = issue("21", body="## Expected files\n- src/board.py\n", has_open_pr=True)
    blocked = issue(
        "20",
        labels=("prio:3", "needs:human"),
        body="## Expected files\n- src/board.py\n- tests/test_board.py\n",
        has_open_pr=True,
    )
    reasons = wait_reasons(blocked, peers=(peer,))
    joined = "\n".join(reasons)
    assert "human" in joined
    assert "open PR" in joined
    assert "overlap" in joined
    assert "#21" in joined


def test_wait_reasons_refuses_untrusted_text_when_ready_came_from_someone_else():
    """DEL-R39: ``ready`` by anyone but the operator refuses the delivery.

    The gate lives in the same list the deliver command's guard reads
    (``wait_reasons``), so ``dev-org deliver`` and its dry run refuse the
    issue exactly when the loop's pick would pass it up, instead of the two
    disagreeing about whether the text is trusted.
    """
    by_stranger = issue("40")
    assert wait_reasons(by_stranger) == []
    assert eligible(by_stranger) is None
    untrusted = BoardIssue(
        external_id="41",
        title="x",
        labels=frozenset({"ready"}),
        body="## Expected files\n- src/x.py\n",
        ready_by_operator=False,
    )
    joined = "\n".join(wait_reasons(untrusted))
    assert "someone else" in joined
    first = eligible(untrusted)
    assert first is not None
    assert "someone else" in first
    assert "someone else" in "\n".join(slice_reasons(untrusted, [untrusted]))


def test_wait_reasons_refuses_untrusted_text_when_a_body_was_edited_since():
    """DEL-R39: a body edited by anyone else since ``ready`` refuses delivery.

    The same two reasons the loop's selection already applies (through
    ``slice_reasons``) now reach the report and the deliver guard through
    ``wait_reasons``, so a later edit holds the issue everywhere at once.
    """
    edited = BoardIssue(
        external_id="42",
        title="x",
        labels=frozenset({"ready"}),
        body="## Expected files\n- src/x.py\n",
        edited_by_other=True,
    )
    joined = "\n".join(wait_reasons(edited))
    assert "edited by someone else" in joined
    first = eligible(edited)
    assert first is not None
    assert "edited by someone else" in first
    assert "edited by someone else" in "\n".join(slice_reasons(edited, [edited]))


def test_overlap_partners_lists_peer_ids_and_ignores_self_and_disjoint_peers():
    mine = issue("30", body="## Expected files\n- src/board.py\n")
    holding = issue("31", body="## Expected files\n- src/board.py\n- tests/test_board.py\n", has_open_pr=True)
    disjoint = issue("32", body="## Expected files\n- docs/work-protocol.md\n", has_open_pr=True)
    assert overlap_partners(mine, (mine, holding, disjoint)) == ["31"]
    assert overlap_partners(mine, (mine, disjoint)) == []


def test_overlap_is_one_way_a_waiting_peer_does_not_block() -> None:
    """A peer with no claim never blocks; only an owner does.

    Dec 2026 regression: the interference gate was mutual, so two open
    issues declaring the same file blocked each other even when neither
    had taken anything. A waiting peer froze a whole priority chain (527
    was blocked by seven overlapping-but-unclaimed issues). The gate must
    be one-way: a peer that merely waits (no PR, no branch) holds nothing
    and never blocks; the file goes to whoever is picked first.
    """
    mine = issue("40", body="## Expected files\n- src/board.py\n", has_open_pr=False, has_branch=False)
    waiting = issue("41", body="## Expected files\n- src/board.py\n", has_open_pr=False, has_branch=False)
    assert overlap_partners(mine, (mine, waiting)) == []


def test_a_peer_with_an_open_pr_or_a_branch_still_blocks() -> None:
    """One-way does not weaken the real safety gate.

    A peer that actually holds the file — an open PR on its branch or an
    existing branch — still blocks an overlapping candidate, in both
    directions: the owner's claim is real, so the waiting candidate must
    wait either way.
    """
    mine = issue("50", body="## Expected files\n- src/service.py\n", has_open_pr=False)
    pr_holder = issue("51", body="## Expected files\n- src/service.py\n", has_open_pr=True)
    branch_holder = issue("52", body="## Expected files\n- src/service.py\n", has_branch=True)
    assert overlap_partners(mine, (mine, pr_holder, branch_holder)) == ["51", "52"]
    assert overlap_partners(pr_holder, (mine, pr_holder)) == []
    # The owner's own claim is not its own blocker; a waiting peer does not
    # block the owner either (nothing returned even though files overlap).
    assert overlap_partners(branch_holder, (mine, branch_holder)) == []


def test_effective_priority_ages_a_waiting_issue_one_band_per_round():
    """Anti-starvation aging (AC5): waiting improves the effective priority.

    Each round an issue has waited subtracts one from its priority number
    (lower = better), never beyond 1, and an issue without an age entry is
    unaffected.
    """
    issue_a = issue("1", labels=("prio:9",))
    assert effective_priority(issue_a, {"1": 0}) == 9
    assert effective_priority(issue_a, {"1": 4}) == 5
    assert effective_priority(issue_a, {"1": 20}) == 1  # capped at the top band
    assert effective_priority(issue_a, {}) == 9  # no age entry: unchanged


def test_select_lets_a_long_waiting_lower_band_beat_fresh_higher_work():
    """A prio:9 issue that has waited long is chosen over fresh prio:2 work.

    Without aging the prio:2 always wins; with enough waiting rounds the
    aged prio:9 competes as prio:1 and is selected first (AC5).
    """
    fresh = issue("20", labels=("prio:2",))
    aged = issue("21", labels=("prio:9",))
    chosen = select([fresh, aged], age={"21": 8})
    assert chosen is not None
    assert chosen.external_id == "21"


def test_select_aging_does_not_displace_higher_priority_work_at_small_age():
    """A small age must not jump a genuinely higher-priority issue (AC5)."""
    fresh = issue("30", labels=("prio:1",))
    aged = issue("31", labels=("prio:9",))
    chosen = select([fresh, aged], age={"31": 3})
    assert chosen is not None
    assert chosen.external_id == "30"  # prio:1 still wins at age 3


def test_a_dependency_inherits_the_priority_of_its_highest_dependent():
    """Priority inheritance (AC6): a prio:1 issue's dependency runs as prio:1.

    A prio:4 issue that a prio:1 issue depends on cannot be left behind
    mid-band: it inherits prio:1, so the chain is not starved behind
    unrelated prio:2 work.
    """
    high = issue("61", labels=("prio:1",), blocked_by=("62",))
    dependency = issue("62", labels=("prio:4",))
    unrelated = issue("63", labels=("prio:2",))
    # 62 is not eligible itself (it is not blocked), 61 is blocked; the
    # dependency 62 is the eligible one that must win over 63.
    board = [high, dependency, unrelated]
    chosen = select(board)
    assert chosen is not None
    assert chosen.external_id == "62"  # inherited prio:1 beats the prio:2


def test_priority_inheritance_propagates_through_a_chain():
    """A chain A -> B -> C passes the priority all the way to the root."""
    a = issue("71", labels=("prio:1",), blocked_by=("72",))
    b = issue("72", labels=("prio:5",), blocked_by=("73",))
    c = issue("73", labels=("prio:9",))
    priorities = inherited_priorities([a, b, c])
    assert priorities["73"] == 1  # the root dependency runs as prio:1
    assert priorities["72"] == 1
    assert priorities["71"] == 1


def test_priority_inheritance_leaves_independent_issues_alone():
    """An issue nobody depends on keeps its own (aged) priority."""
    solo = issue("81", labels=("prio:7",))
    priorities = inherited_priorities([solo])
    assert priorities["81"] == 7


# -- the pick: only slices, in priority then number order (BOARD-R13..R16) ----


def slice_body(files: tuple[str, ...], depends: tuple[str, ...] = (), criteria: int = 2) -> str:
    """One BOARD-R4 body with the given files, dependencies and criteria."""
    lines = ["## Why", "", "Something is missing.", "", "## Acceptance criteria", ""]
    lines += [f"- [ ] Criterion {n}." for n in range(1, criteria + 1)]
    lines += ["", "## Expected files", ""]
    lines += [f"- {path}" for path in files]
    lines += ["", "## Depends on", ""]
    lines += [f"- #{number}" for number in depends] or ["- nothing"]
    return "\n".join(lines) + "\n"


def slice_issue(
    number: str, *, prio: int = 2, files: tuple[str, ...] = ("src/x.py",), **kwargs: object
) -> BoardIssue:
    """A delivery-shaped issue: one type, one priority, ready unless said otherwise."""
    labels = {"type:delivery", f"prio:{prio}"}
    labels |= set(kwargs.pop("extra_labels", ()))  # type: ignore[arg-type]
    if kwargs.pop("ready", True):
        labels.add("ready")
    depends = kwargs.pop("depends", ())
    criteria = int(kwargs.pop("criteria", 2))  # type: ignore[arg-type]
    body = str(kwargs.pop("body", slice_body(files, depends, criteria)))  # type: ignore[arg-type]
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset(labels),
        body=body,
        **kwargs,  # type: ignore[arg-type]
    )


def story() -> list[BoardIssue]:
    """The reference story's open issues before the 09:00 look (spec/story.md)."""
    epic = BoardIssue(
        external_id="10",
        title="Checkout a customer can trust",
        labels=frozenset({"type:epic"}),
        body="## Outcome\n\nTrust.\n\n## Done when\n\n- It works.\n",
    )
    return [
        epic,
        slice_issue("11", prio=1, files=("shop/cart.py", "shop/templates/cart.html", "tests/test_cart.py")),
        slice_issue("12", prio=1, files=("shop/templates/cart.html", "tests/test_cart.py")),
        slice_issue(
            "13",
            prio=2,
            files=(
                "shop/money.py",
                "shop/templates/product.html",
                "shop/templates/order.html",
                "shop/templates/cart.html",
                "tests/test_prices.py",
            ),
        ),
        slice_issue("14", prio=2, depends=("12",), dependencies={"12": "open"}),
        slice_issue("15", prio=2, extra_labels=("needs:human",)),
        slice_issue("16", prio=3, criteria=4, extra_labels=("needs:split",)),
        slice_issue("17", prio=3, ready=False),
    ]


def test_the_story_picks_11_first():
    chosen = pick(story())
    assert chosen is not None
    assert chosen.external_id == "11"


def test_the_story_holds_12_and_13_for_the_shared_cart_template():
    issues = story()
    running = [declared_files(issues[1])]  # #11 is in flight
    remaining = [issue for issue in issues if issue.external_id != "11"]
    held: list[str] = []

    def note(issue: BoardIssue, _reason: str) -> None:
        held.append(issue.external_id)

    chosen = pick(remaining, running_files=running, on_skip=note)
    assert chosen is None  # #14 waits for #12, #15 and #16 are held back, #17 is not ready
    assert held == ["12", "13"]


def test_the_story_never_picks_the_issues_waiting_for_the_operator():
    """#15 (needs:human) and #16 (needs:split) are skipped; #17 waits for ready."""
    issues = [issue for issue in story() if issue.external_id in ("15", "16", "17")]
    assert pick(issues) is None
    by_number = {issue.external_id: issue for issue in issues}
    assert "it needs a human decision" in slice_reasons(by_number["15"], issues)
    assert "it must be split first" in slice_reasons(by_number["16"], issues)
    assert "it is not labelled ready" in slice_reasons(by_number["17"], issues)


def test_the_story_issue_seventeen_is_next_once_the_operator_marks_it_ready():
    """The operator's ready is the go: #17 becomes the next pick (BOARD-R14)."""
    issues = story()
    running = [declared_files(issues[1])]  # #11 is in flight
    remaining = [issue for issue in issues if issue.external_id != "11"]
    assert pick(remaining, running_files=running) is None  # nothing may start now
    marked = [issue if issue.external_id != "17" else slice_issue("17", prio=3) for issue in remaining]
    chosen = pick(marked, running_files=running)
    assert chosen is not None
    assert chosen.external_id == "17"  # the only clear band left, once ready is added


def test_a_directory_holds_every_path_under_it():
    issues = [
        slice_issue("1", prio=1, files=("shop/payment/card.py",)),
        slice_issue("2", prio=2, files=("shop/payments.py",)),
    ]
    held: list[str] = []
    chosen = pick(
        issues,
        running_files=[frozenset({"shop/payment/"})],
        on_skip=lambda i, _r: held.append(i.external_id),
    )
    assert held == ["1"]
    assert chosen is not None
    assert chosen.external_id == "2"
    assert files_overlap({"shop/payment/"}, {"shop/payment/card.py"})
    assert not files_overlap({"shop/payment/"}, {"shop/payments.py"})


def test_a_dependency_closed_as_not_planned_waits_with_its_words():
    issue = slice_issue("14", depends=("12",), dependencies={"12": "not_planned"})
    reasons = slice_reasons(issue, [issue])
    assert "#12 closed, not done" in reasons
    assert pick([issue]) is None


def test_a_depends_on_item_naming_a_pull_request_is_bad_depends_and_not_picked():
    """An item naming a PR or no issue here is the fault ``bad_depends``.

    A ``## Depends on`` edge may point only at an issue of this repository
    (BOARD-R4, BOARD-R6). A number that is no open issue on the board — a
    pull request, or nothing at all — earns ``bad_depends``, so the issue is
    not a slice and the loop never picks it (t-GH-665).
    """
    pr_number = slice_issue("23", prio=1, depends=("900",))
    reasons = slice_reasons(pr_number, [pr_number])
    assert "is not an issue here" in " ".join(reasons)
    assert pick([pr_number]) is None


def test_a_label_outside_the_table_never_changes_the_pick():
    policy = slice_issue("20", prio=1, extra_labels=("area:policy",))
    plain = slice_issue("21", prio=1)
    chosen = pick([plain, policy])
    assert chosen is not None
    assert chosen.external_id == "20"  # the lower number, as if the area label were not there


def test_an_issue_without_exactly_one_type_label_is_never_picked():
    untyped = BoardIssue(
        external_id="30",
        title="untyped",
        labels=frozenset({"prio:1", "ready"}),
        body=slice_body(("src/a.py",)),
    )
    clear = slice_issue("31", prio=3)
    chosen = pick([untyped, clear])
    assert chosen is not None
    assert chosen.external_id == "31"


def test_a_delivery_without_exactly_one_priority_label_is_never_picked():
    unprioritised = BoardIssue(
        external_id="32",
        title="no priority",
        labels=frozenset({"type:delivery", "ready"}),
        body=slice_body(("src/a.py",)),
    )
    clear = slice_issue("33", prio=3)
    chosen = pick([unprioritised, clear])
    assert chosen is not None
    assert chosen.external_id == "33"


def test_an_epic_is_never_picked():
    epic = BoardIssue(external_id="40", title="epic", labels=frozenset({"type:epic"}))
    clear = slice_issue("41", prio=3)
    chosen = pick([epic, clear])
    assert chosen is not None
    assert chosen.external_id == "41"


def test_pick_orders_by_priority_then_number():
    assert pick([slice_issue("5", prio=2), slice_issue("9", prio=1)]) is not None
    chosen = pick([slice_issue("5", prio=2), slice_issue("9", prio=1)])
    assert chosen is not None
    assert chosen.external_id == "9"
    chosen = pick([slice_issue("10", prio=1), slice_issue("9", prio=1)])
    assert chosen is not None
    assert chosen.external_id == "9"  # number, not text: "9" before "10"


def test_an_edit_notice_is_written_once_and_the_attempt_keeps_its_text():
    started = AttemptText(external_id="13", body="old body", ready=True)
    same = BoardIssue(external_id="13", title="same", labels=frozenset({"ready"}), body="old body")
    assert edit_notice(started, same) is None
    edited = BoardIssue(external_id="13", title="edited", labels=frozenset({"ready"}), body="new body")
    notice = edit_notice(started, edited)
    assert notice is not None
    assert notice["change"] == "the body"
    assert notice["next"] == "the attempt keeps its text"
    unready = BoardIssue(external_id="13", title="unready", labels=frozenset(), body="old body")
    notice = edit_notice(started, unready)
    assert notice is not None
    assert notice["next"] == "waiting: not marked ready"


def test_actual_files_reads_the_recorded_section():
    body = "## Expected files\n- src/expected.py\n\n## Actual files\n- src/actual.py\n- tests/test_x.py\n"
    assert actual_files(body) == frozenset({"src/actual.py", "tests/test_x.py"})
    assert expected_files(body) == frozenset({"src/expected.py"})
    assert actual_files("## Expected files\n- src/x.py\n") == frozenset()
    assert actual_files("A body with no actual files section.") == frozenset()


def test_set_actual_files_replaces_an_older_section_and_keeps_expected():
    body = (
        "Intro.\n"
        "## Expected files\n- src/expected.py\n"
        "\n## Actual files\n- src/old.py\n"
        "\nA trailing paragraph.\n"
    )
    wrote = set_actual_files(body, ["tests/test_x.py", "src/actual.py"])
    assert actual_files(wrote) == frozenset({"src/actual.py", "tests/test_x.py"})
    assert expected_files(wrote) == frozenset({"src/expected.py"})
    assert "src/old.py" not in wrote
    assert "A trailing paragraph." in wrote


def test_set_actual_files_inserts_a_section_when_none_was_there():
    body = "## Expected files\n- src/expected.py\n"
    wrote = set_actual_files(body, ["src/actual.py"])
    assert expected_files(wrote) == frozenset({"src/expected.py"})
    assert actual_files(wrote) == frozenset({"src/actual.py"})


def test_set_actual_files_with_no_files_drops_the_section():
    body = "## Expected files\n- src/expected.py\n\n## Actual files\n- src/stale.py\n"
    wrote = set_actual_files(body, [])
    assert actual_files(wrote) == frozenset()
    assert "Actual files" not in wrote
    assert expected_files(wrote) == frozenset({"src/expected.py"})


def test_claimed_files_uses_actual_when_a_pr_is_open_else_expected():
    open_pr = issue(
        "71",
        body="## Expected files\n- src/expected.py\n\n## Actual files\n- src/actual.py\n",
        has_open_pr=True,
    )
    no_pr = issue("72", body="## Expected files\n- src/expected.py\n")
    assert claimed_files(open_pr) == frozenset({"src/actual.py"})
    assert claimed_files(no_pr) == frozenset({"src/expected.py"})


def test_overlap_uses_actual_files_when_the_peer_has_an_open_pull_request():
    """AC2: two issues whose expected files differ are not run at once.

    Their expected files differ, but once one has an open pull request the
    overlap check reads its actual files, which overlap the other's work.
    """
    peer = issue(
        "81",
        body="## Expected files\n- src/expected.py\n\n## Actual files\n- src/shared.py\n",
        has_open_pr=True,
        labels=("prio:1",),
    )
    candidate = issue(
        "82",
        labels=("prio:2",),
        body="## Expected files\n- src/shared.py\n",
    )
    # Expected files differ (src/expected.py vs src/shared.py), but the peer's
    # open PR records its actual files as overlapping the candidate's expected.
    assert overlap_partners(candidate, (peer, candidate)) == ["81"]
    assert wait_reasons(candidate, peers=(peer, candidate)) != []
    # With no open PR the peer claims only its expected files, so no overlap.
    peer_without_pr = issue(
        "81",
        body="## Expected files\n- src/expected.py\n\n## Actual files\n- src/shared.py\n",
        has_open_pr=False,
        labels=("prio:1",),
    )
    assert overlap_partners(candidate, (peer_without_pr, candidate)) == []
