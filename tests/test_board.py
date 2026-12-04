"""Board selection: the next clear, eligible issue (the loop's choice).

src/dev_org/core/board.py chooses the next delivery from the open issues:
a delivery (not an epic), no open PR/branch, no human decision needed, and
the highest priority first. These tests pin the selection rules so the
loop cannot be silently widened.
"""

from __future__ import annotations

from dev_org.core.board import (
    BoardIssue,
    effective_priority,
    eligible,
    expected_files,
    has_expected_files,
    inherited_priorities,
    overlap_partners,
    parse_blocked_by,
    priority_of,
    select,
    wait_reasons,
)


def issue(number: str, **kwargs: object) -> BoardIssue:
    """A board issue with the given fields, defaults for the rest.

    The ``ready`` label and an expected-files body are always present, so a
    run-of-the-mill delivery is eligible and a test that pins another gate
    (an epic, an open PR) still reaches that gate. A test that wants to show
    the ``ready`` gate builds a ``BoardIssue`` without it directly.
    """
    labels = frozenset(kwargs.get("labels", ())) | {"ready"}  # type: ignore[arg-type]
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=labels,
        has_open_pr=bool(kwargs.get("has_open_pr", False)),
        has_branch=bool(kwargs.get("has_branch", False)),
        body=str(kwargs.get("body", "## Expected files\n- src/x.py\n")),
        blocked_by=frozenset(kwargs.get("blocked_by", ())),  # type: ignore[arg-type]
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
    """An open "Blocked by" dependency holds the issue back (t-GH-259)."""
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


def test_parse_blocked_by_reads_declared_dependencies_from_the_body():
    assert parse_blocked_by("Blocked by #12, #4") == frozenset({"12", "4"})
    assert parse_blocked_by("Blocked by #77\nMore text\nBlocked by: #2") == frozenset({"77", "2"})
    assert parse_blocked_by("No blockers here") == frozenset()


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
    peer = issue("21", body="## Expected files\n- src/board.py\n")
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


def test_overlap_partners_lists_peer_ids_and_ignores_self_and_disjoint_peers():
    mine = issue("30", body="## Expected files\n- src/board.py\n")
    overlapping = issue("31", body="## Expected files\n- src/board.py\n- tests/test_board.py\n")
    disjoint = issue("32", body="## Expected files\n- docs/work-protocol.md\n")
    assert overlap_partners(mine, (mine, overlapping, disjoint)) == ["31"]
    assert overlap_partners(mine, (mine, disjoint)) == []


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
