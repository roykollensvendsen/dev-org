"""A draft that only the local run failed turns ready on a green CI (issue #1199)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.merge.drafts import ready_on_ci, ready_on_ci_round
from dev_org.core.merge.drafts.draft_promote import DRAFT_LABELS
from dev_org.core.merge.drafts.ready_on_ci import WAITING_ON_CI, WaitingDraft, look, waiting_reason

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable


class FakeGitHub:
    """A fake gateway: CI's checks per head, and the pull request's state."""

    def __init__(self, checks: dict[str, str]) -> None:
        self.checks = checks
        self.body = "draft text"
        self.labels = set(DRAFT_LABELS)
        self.draft = True
        self.touched: set[str] = set()

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return self.checks if sha == "abc123" else {}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.touched.add(pr)
        self.body = body

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        self.touched.add(pr)
        self.labels -= set(labels)

    def mark_pr_ready(self, pr: str) -> None:
        self.touched.add(pr)
        self.draft = False


def _draft() -> WaitingDraft:
    return WaitingDraft(
        pr="1300",
        head="abc123",
        criteria={"1": "tests/test_x.py::test_one", "2": "tests/test_x.py::test_two"},
        closing_line="Closes #1199",
        local_failures=("tests/test_other.py::test_flaky",),
    )


def _events() -> tuple[list[tuple[str, dict[str, object]]], Callable[[str, dict[str, object]], None]]:
    events: list[tuple[str, dict[str, object]]] = []
    return events, lambda kind, data: events.append((kind, data))


def test_proven_draft_with_red_local_run_waits_on_ci() -> None:
    reason = waiting_reason(
        criteria={"1": "tests/test_x.py::test_one"}, local_run_passed=False, changed_files=("src/a.py",)
    )
    assert reason == WAITING_ON_CI


def test_green_ci_turns_the_draft_ready() -> None:
    gh = FakeGitHub({"lint": "success", "tests": "success"})
    events, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.READY
    assert not gh.draft
    assert not gh.labels
    assert gh.touched == {"1300"}
    assert "Closes #1199" in gh.body
    assert "checked by CI on abc123" in gh.body
    assert events == [
        (
            "delivery.ready_on_ci",
            {"pr": "1300", "head": "abc123", "local_failures": ["tests/test_other.py::test_flaky"]},
        )
    ]


def test_running_ci_keeps_waiting() -> None:
    gh = FakeGitHub({"lint": "success", "tests": "in_progress"})
    events, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.WAITING
    assert gh.draft
    assert events == []


def test_red_ci_keeps_the_draft_and_names_failing_checks() -> None:
    gh = FakeGitHub({"lint": "success", "tests": "failure"})
    events, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.KEPT_DRAFT
    assert gh.draft
    assert gh.labels == set(DRAFT_LABELS)
    assert "- tests" in gh.body
    assert events[0][0] == "delivery.ci_red"


class MainRedGitHub(FakeGitHub):
    """A fake gateway that also answers whether a red was main's own, and brings a PR up to date."""

    def __init__(self, checks: dict[str, str], *, answer: bool | Exception) -> None:
        super().__init__(checks)
        self.answer = answer
        self.main_scan_red = False
        self.updates: list[str] = []

    def red_only_from_main(self, *, pr: str) -> bool:
        self.asked = pr
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def waits_for_main_scan(self, *, pr: str) -> bool:
        del pr
        return self.main_scan_red

    def rebase_pr(self, *, pr: str) -> bool:
        self.updates.append(pr)
        return True


def test_a_draft_red_only_from_main_is_updated_and_starts_no_diagnosis(tmp_path: pathlib.Path) -> None:
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")
    register.add(_draft())
    gh = MainRedGitHub({"lint": "success", "tests": "failure"}, answer=True)
    events, emit = _events()
    outcomes = ready_on_ci_round.look_round(gh, emit, register)
    assert outcomes == {"1300": ready_on_ci.WAITING}
    assert gh.updates == ["1300"]
    assert [kind for kind, _ in events] == ["delivery.waiting_on_ci", "ci.red_from_main"]
    assert register.get("1300") is not None  # the next look follows the updated head
    assert register.handback_issues() == frozenset()


def test_a_draft_waits_untouched_until_main_passes_the_secret_scan() -> None:
    gh = MainRedGitHub({"lint": "success", "secrets": "failure"}, answer=True)
    gh.main_scan_red = True
    events, emit = _events()

    assert [look(gh, _draft(), emit), look(gh, _draft(), emit)] == [ready_on_ci.WAITING] * 2
    assert (gh.updates, gh.body, gh.draft) == ([], "draft text", True)
    assert {kind for kind, _ in events} == {"ci.red_from_main"}

    gh.main_scan_red = False
    assert look(gh, _draft(), emit) == ready_on_ci.WAITING
    assert gh.updates == ["1300"]


#: Not all main's, or no test named in the failed jobs (both answer False), and an unknown answer.
@pytest.mark.parametrize(
    "answer", [False, RuntimeError("GitHub did not answer")], ids=["not-mains", "unknown"]
)
def test_a_draft_whose_red_is_not_mains_still_writes_ci_red(answer: object) -> None:
    assert isinstance(answer, (bool, Exception))
    gh = MainRedGitHub({"lint": "success", "tests": "failure"}, answer=answer)
    events, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.KEPT_DRAFT
    assert gh.updates == []
    assert [kind for kind, _ in events] == ["delivery.ci_red"]


def test_red_ci_keeps_status_lines_that_say_the_draft_is_not_ready() -> None:
    old = f"Status: waiting on CI.\n\n{_INTENT}\nCloses #1199\n"
    gh = OpenDraftGitHub({"tests": "failure"}, old)
    _, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.KEPT_DRAFT
    assert gh.draft
    assert gh.body.startswith("Status: checks failed.")
    assert "the change is not ready" in gh.body
    assert "Kept as a draft" in gh.body


def test_unproven_criterion_is_left_alone() -> None:
    reason = waiting_reason(
        criteria={"1": "tests/test_x.py::test_one", "2": None}, local_run_passed=False, changed_files=()
    )
    assert reason is None


def test_workflow_change_never_waits_on_ci() -> None:
    reason = waiting_reason(
        criteria={"1": "tests/test_x.py::test_one"},
        local_run_passed=False,
        changed_files=(".github/workflows/ci.yml",),
    )
    assert reason is None


def test_green_local_run_needs_no_wait() -> None:
    assert waiting_reason(criteria={"1": "t"}, local_run_passed=True, changed_files=()) is None


def test_look_all_judges_each_draft_once() -> None:
    gh = FakeGitHub({"tests": "success"})
    _, emit = _events()
    assert ready_on_ci.look_all(gh, (_draft(),), emit) == {"1300": ready_on_ci.READY}


_INTENT = "## Intent\n\nA draft turned ready keeps the words its delivery wrote.\n"
_CHANGED = "## What changed\n\n- The ready step replaces only the criteria.\n"


class OpenDraftGitHub(FakeGitHub):
    """A fake gateway that also tells the pull request's state, head and text now (issue #2293)."""

    def __init__(self, checks: dict[str, str], body: str) -> None:
        super().__init__(checks)
        self.body = body

    def pr_head(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "open", "merged": False, "head": "abc123", "body": self.body}


def test_ready_on_ci_keeps_intent_and_what_changed_word_for_word() -> None:
    old = f"{_INTENT}\n{_CHANGED}\n## Acceptance criteria\n\n- [ ] 1. not met locally\n\nCloses #1199\n"
    gh = OpenDraftGitHub({"tests": "success"}, old)
    _, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.READY
    assert gh.body.startswith(f"{_INTENT}\n{_CHANGED}\n## Acceptance criteria\n")
    assert "not met locally" not in gh.body
    assert "- [x] 1. `tests/test_x.py::test_one` (checked by CI on abc123)" in gh.body
    assert "tests/test_other.py::test_flaky" in gh.body
    assert gh.body.count("Closes #1199") == 1


def test_ready_on_ci_keeps_sections_after_the_criteria() -> None:
    push_on = "## What a reviewer should push on\n\n- The heading match.\n"
    old = f"{_INTENT}\n## Criteria\n\n- [ ] 1. old\n\n{push_on}\nCloses #1199\n"
    body = ready_on_ci.ready_body(_draft(), old)
    assert body.startswith(f"{_INTENT}\n## Criteria\n\n- [x] 1.")
    assert f"\n{push_on}\nCloses #1199\n" in body
    assert "- [ ] 1. old" not in body


def test_text_without_criteria_gets_them_above_the_closing_line_once() -> None:
    old = f"{_INTENT}\n{_CHANGED}\nCloses #1199\n"
    gh = OpenDraftGitHub({"tests": "success"}, old)
    _, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.READY
    assert gh.body.startswith(f"{_INTENT}\n{_CHANGED}\n## Acceptance criteria\n")
    assert gh.body.count("Closes #1199") == 1
    assert gh.body.index("checked by CI") < gh.body.index("Closes #1199")
    assert gh.body.rstrip().endswith("Closes #1199")


def test_ready_on_ci_drops_the_draft_status_lines_above_the_intent() -> None:
    status = "Status: waiting on CI. Needs you: nothing. The checks here failed; the change is not ready.\n"
    old = f"{status}\n{_INTENT}\n{_CHANGED}\n## Acceptance criteria\n\n- [ ] 1. old\n\nCloses #1199\n"
    gh = OpenDraftGitHub({"tests": "success"}, old)
    _, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.READY
    assert gh.body.startswith(f"{_INTENT}\n{_CHANGED}\n## Acceptance criteria\n")
    assert "Status:" not in gh.body
    assert "not ready" not in gh.body


def test_text_without_closing_line_gets_it_once_at_the_end() -> None:
    body = ready_on_ci.ready_body(_draft(), _INTENT)
    assert body.startswith(_INTENT)
    assert body.count("Closes #1199") == 1
    assert body.rstrip().endswith("Closes #1199")


class MovingGitHub(FakeGitHub):
    """One draft whose branch can get a new head, with CI's checks for each head (issue #2925)."""

    def __init__(self, checks: dict[str, dict[str, str]]) -> None:
        super().__init__({})
        self.by_head = checks
        self.pull: dict[str, object] = {"state": "open", "merged": False, "head": "abc123", "draft": True}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return self.by_head.get(sha, {})

    def pr_head(self, *, pr: str) -> dict[str, object]:
        del pr
        return self.pull | {"body": self.body}


def _round_on(
    tmp_path: pathlib.Path, github: MovingGitHub
) -> tuple[Callable[[], object], ready_on_ci_round.WaitingDrafts, list[tuple[str, dict[str, object]]]]:
    """The loop's own step over one waiting draft, with its register and the events it writes."""
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")
    register.add(_draft())
    events, emit = _events()
    return ready_on_ci_round.with_ready_on_ci(None, lambda: github, emit, register), register, events


def test_a_draft_whose_head_moves_is_still_watched_on_the_new_head(tmp_path: pathlib.Path) -> None:
    github = MovingGitHub({"abc123": {"tests": "success"}, "def456": {"tests": "in_progress"}})
    step, register, events = _round_on(tmp_path, github)
    github.pull["head"] = "def456"
    step()
    step()
    waiting = register.get("1300")
    assert waiting is not None
    assert waiting.head == "def456"
    assert waiting.criteria == _draft().criteria
    assert github.draft  # the old head's green CI says nothing about the new one
    moved = {"pr": "1300", "head": "def456", "from": "abc123"}
    assert [data for kind, data in events if kind == ready_on_ci.MOVED_EVENT] == [moved]


def test_a_moved_draft_turns_ready_once_ci_is_green_on_the_new_head(tmp_path: pathlib.Path) -> None:
    github = MovingGitHub({"def456": {"tests": "in_progress"}})
    step, register, _ = _round_on(tmp_path, github)
    github.pull["head"] = "def456"
    step()
    assert github.draft
    github.by_head["def456"] = {"tests": "success"}
    step()
    assert not github.draft
    assert "checked by CI on def456" in github.body
    assert "abc123" not in github.body
    assert register.all() == ()


@pytest.mark.parametrize(
    ("now", "reason"),
    [
        ({"state": "closed"}, "closed"),
        ({"state": "closed", "merged": True}, "merged"),
        ({"draft": False}, "turned ready"),
    ],
)
def test_a_draft_that_no_longer_waits_is_dropped_even_when_its_head_moved(
    tmp_path: pathlib.Path, now: dict[str, object], reason: str
) -> None:
    github = MovingGitHub({"def456": {"tests": "success"}})
    step, register, events = _round_on(tmp_path, github)
    github.pull |= {"head": "def456"} | now
    step()
    assert register.all() == ()
    assert events[-1] == (ready_on_ci.GONE_EVENT, {"pr": "1300", "head": "abc123", "reason": reason})
    assert github.touched == set()


def test_a_later_registration_is_not_moved_by_an_older_look(tmp_path: pathlib.Path) -> None:
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")
    register.add(_draft())
    register.move("1300", old="older", new="def456")
    assert register.all() == (_draft(),)
