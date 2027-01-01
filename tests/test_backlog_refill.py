"""The idle lane keeps a stock of free ready issues (issue #1520)."""

from __future__ import annotations

from dev_org.model.backlog.backlog_refill import (
    REFILL_EVENT,
    Candidate,
    DraftMend,
    covering_issue,
    free_ready,
    plan_mended,
    plan_refill,
    refill,
)
from dev_org.model.board.board import BoardIssue


def _body(*files: str) -> str:
    listed = "\n".join(f"- {name}" for name in files)
    return (
        "## Why\n\nx\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
        f"## Expected files\n\n{listed}\n\n## Depends on\n\n- nothing\n"
    )


def _ready(number: str, *files: str, **extra: object) -> BoardIssue:
    return BoardIssue(number, f"issue {number}", labels=frozenset({"ready"}), body=_body(*files), **extra)  # type: ignore[arg-type]


def _slice(title: str, *files: str, priority: int = 3) -> Candidate:
    return Candidate(epic="100", title=title, body=_body(*files), priority=priority)


class FakeBoard:
    """A board that numbers the issues filed on it."""

    def __init__(self) -> None:
        self.filed: list[Candidate] = []

    def __call__(self, candidate: Candidate) -> str:
        self.filed.append(candidate)
        return str(200 + len(self.filed))


def test_free_ready_leaves_out_prs_waits_and_in_flight_files() -> None:
    issues = [
        _ready("1", "a.py"),
        _ready("2", "b.py", has_open_pr=True),
        _ready("3", "c.py", dependencies={"9": "open"}),
        _ready("4", "d.py"),
        BoardIssue("5", "not ready", body=_body("e.py")),
    ]
    assert [i.external_id for i in free_ready(issues, {"d.py"})] == ["1"]


def test_refill_fills_to_twice_the_lanes_and_no_further() -> None:
    board, events = FakeBoard(), []
    issues = [_ready("1", "a.py")]
    candidates = [_slice(f"s{n}", f"f{n}.py") for n in range(5)]
    plan = plan_refill(issues, candidates, lanes=2)
    filed = refill(plan, board, lambda name, data: events.append((name, data)))
    assert filed == ["201", "202", "203"]
    assert [c.title for c in board.filed] == ["s0", "s1", "s2"]
    # A stock at the target files nothing more.
    stocked = [*issues, *(_ready(n, f"f{i}.py") for i, n in enumerate(filed))]
    assert plan_refill(stocked, candidates[3:], lanes=2).chosen == ()


def test_colliding_slices_are_passed_over_for_the_next() -> None:
    issues = [_ready("1", "taken.py")]
    candidates = [
        _slice("flight", "running.py"),
        _slice("pr", "pr.py"),
        _slice("ready", "taken.py"),
        _slice("clear", "clear.py"),
    ]
    plan = plan_refill(issues, candidates, lanes=1, in_flight_files={"running.py"}, pr_files=[{"pr.py"}])
    assert [c.title for c in plan.chosen] == ["clear"]
    # Contended files come first, so the order follows the contention count.
    assert sorted(why for _, why in plan.passed_over) == [
        "its files overlap a delivery in flight",
        "its files overlap an open pull request",
        "its files overlap another free ready issue",
    ]


def test_priority_first_then_the_most_contended_file() -> None:
    issues = [BoardIssue(str(n), "x", body=_body("hot.py")) for n in range(3)]
    candidates = [_slice("cold", "cold.py"), _slice("hot", "hot.py"), _slice("urgent", "u.py", priority=1)]
    plan = plan_refill(issues, candidates, lanes=1)
    assert [c.title for c in plan.chosen] == ["urgent", "hot"]
    # Without the contention the tie keeps the epic's own order.
    plan = plan_refill([], candidates, lanes=1)
    assert [c.title for c in plan.chosen] == ["urgent", "cold"]


def test_each_refill_writes_one_event_naming_filed_and_passed_over() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    plan = plan_refill(
        [], [_slice("busy", "x.py"), _slice("free", "y.py")], lanes=1, in_flight_files={"x.py"}
    )
    refill(plan, FakeBoard(), lambda name, data: events.append((name, data)))
    assert len(events) == 1
    name, data = events[0]
    assert name == REFILL_EVENT
    assert data["filed"] == [{"external_id": "201", "epic": "100", "title": "free"}]
    assert data["passed_over"] == [
        {"epic": "100", "title": "busy", "why": "its files overlap a delivery in flight"}
    ]


def _delivery(number: str, *files: str) -> BoardIssue:
    """An open delivery issue that is not ready, so only the repeat check can stop a draft."""
    return BoardIssue(number, f"issue {number}", labels=frozenset({"type:delivery"}), body=_body(*files))


def test_a_draft_repeating_an_open_issue_is_not_filed_but_a_shared_test_is() -> None:
    issues = [_delivery("2958", "src/a.py", "src/b.py", "tests/test_a.py")]
    repeat = _slice("repeat", "src/a.py", "src/b.py", "tests/test_new_name.py")
    shared_test = _slice("shared test", "src/c.py", "tests/test_a.py")
    plan = plan_refill(issues, [repeat, shared_test], lanes=1)
    assert [c.title for c in plan.chosen] == ["shared test"]
    assert [c.title for c, _why in plan.passed_over] == ["repeat"]


def test_the_event_names_the_open_issue_that_covers_a_draft() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    plan = plan_refill([_delivery("2958", "src/a.py")], [_slice("repeat", "src/a.py")], lanes=1)
    assert refill(plan, FakeBoard(), lambda name, data: events.append((name, data))) == []
    assert events[0][1]["passed_over"] == [
        {"epic": "100", "title": "repeat", "why": "open issue #2958 already covers its files"}
    ]


def test_a_draft_is_a_repeat_only_when_one_issue_names_all_its_source_files() -> None:
    draft = _slice("two files", "src/a.py", "src/b.py")
    apart = [_delivery("1", "src/a.py"), _delivery("2", "src/b.py")]
    assert covering_issue(draft, apart) is None
    epic = BoardIssue("3", "epic", labels=frozenset({"type:epic"}), body=draft.body)
    assert covering_issue(draft, [epic]) is None
    assert covering_issue(draft, [*apart, _delivery("4", "src/a.py", "src/b.py", "src/c.py")]) == "4"
    assert covering_issue(draft, [_delivery("5", "`src/a.py`", "`src/b.py`")]) == "5"


def test_a_draft_of_tests_alone_repeats_only_an_issue_with_the_same_files() -> None:
    draft = _slice("guard", "tests/test_guard.py")
    assert covering_issue(draft, [_delivery("1", "src/a.py", "tests/test_guard.py")]) is None
    assert covering_issue(draft, [_delivery("2985", "tests/test_guard.py")]) == "2985"


def _draft(title: str, depends: str | None, *files: str) -> Candidate:
    """A slice whose ``## Depends on`` section is ``depends``, or missing when None."""
    body = _body(*files).split("## Depends on")[0].rstrip() + "\n"
    if depends is not None:
        body += f"\n## Depends on\n\n{depends}\n"
    return Candidate(epic="100", title=title, body=body)


def _closes(number: int) -> int | None:
    """Pull request 2226 closes issue 7, pull request 2267 closes none; the rest are issues."""
    return {2226: 7, 2267: None}.get(number, number)


def test_a_missing_list_and_a_pull_request_number_are_mended_and_filed() -> None:
    board = [BoardIssue("7", "open prerequisite", body=_body("z.py"))]
    drafts = [_draft("bare", None, "a.py"), _draft("prs", "- #2226\n- #2267", "b.py")]
    # Without the board read only the list's form is mended; the pull request numbers still fail.
    assert [c.title for c in plan_refill(board, drafts, lanes=1).chosen] == ["bare"]
    plan = plan_mended(board, drafts, lanes=1, mend=DraftMend(issue_for=_closes))
    assert [c.title for c in plan.chosen] == ["bare", "prs"]
    assert "## Depends on\n\n- nothing\n" in plan.chosen[0].body
    assert "## Depends on\n\n- #7\n" in plan.chosen[1].body
    filed = refill(plan, FakeBoard(), lambda _name, _data: None)
    assert filed == ["201", "202"]


def test_a_draft_still_failing_goes_back_once_with_the_fault_text() -> None:
    asked: list[str] = []

    def redraft(candidate: Candidate, fault: str) -> Candidate:
        asked.append(fault)
        return _draft(candidate.title, "- #2267", "c.py")

    bad = Candidate(epic="100", title="bad", body="## Why\n\nno criteria\n")
    plan = plan_mended([], [bad], lanes=1, mend=DraftMend(issue_for=_closes, redraft=redraft))
    assert [c.title for c in plan.chosen] == ["bad"]
    assert len(asked) == 1
    assert asked[0] == plan.redrafted[0][1]
    assert "## Depends on\n\n- nothing\n" in plan.chosen[0].body  # the second draft is mended too
    # A second draft that fails too is passed over, and the trace names both faults.
    events: list[tuple[str, dict[str, object]]] = []
    still = DraftMend(redraft=lambda c, _fault: Candidate(c.epic, c.title, "## Why\n\nstill bare\n"))
    plan = plan_mended([], [bad], lanes=1, mend=still)
    refill(plan, FakeBoard(), lambda name, data: events.append((name, data)))
    data = events[0][1]
    why = data["passed_over"][0]["why"]  # type: ignore[index]
    assert why.startswith(f"it fails ready-check: {plan.redrafted[0][1]}")
    assert "sent back once, it still fails: " in why
    assert data["redrafted"] == [{"epic": "100", "title": "bad", "fault": plan.redrafted[0][1]}]


def test_a_slice_that_fails_ready_check_is_passed_over() -> None:
    unlabelled = Candidate(epic="100", title="bare", body="## Why\n\nno criteria\n")
    plan = plan_refill([], [unlabelled, _slice("good", "good.py")], lanes=1)
    assert [c.title for c in plan.chosen] == ["good"]
    assert plan.passed_over[0][1].startswith("it fails ready-check: ")
