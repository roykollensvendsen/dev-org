"""An unexplained failure gets one diagnosis session that names its cause (t-GH-1982)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.failures.failure_diagnosis import (
    BRANCH,
    DIAGNOSED,
    NOT_READY,
    UNMERGEABLE,
    FailureDiagnosis,
    mergeable_branch,
    passing,
    read_result,
)
from dev_org.core.merge.steps.merge.model import pull_request_from_mapping
from dev_org.entries.commands.diagnose import diagnosis_wiring

if TYPE_CHECKING:
    from pathlib import Path


def _record(error: str, *, day: str = "2026-12-19", pr: str = "1633") -> dict[str, object]:
    return {
        "event_type": "loop.merge_failed",
        "occurred_at": f"{day}T03:49:42+00:00",
        "payload": {"pr": pr, "error": error, "head": "abc"},
    }


class _Engine:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    def diagnose(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answer


_FIX = (
    'Hypotheses...\nDIAGNOSIS: {"result": "pr", "ref": "2001", '
    '"branch": "devorg/diagnosis-1633-hunk-folder", "cause": "the hunk folder is reused"}'
)


_Events = list[tuple[str, dict[str, object]]]


def _guard(answer: str = _FIX, limit: int = 10) -> tuple[FailureDiagnosis, _Engine, _Events]:
    events: _Events = []
    engine = _Engine(answer)
    guard = FailureDiagnosis(engine, lambda name, payload: events.append((name, payload)), limit)
    return guard, engine, events


def test_an_unexplained_failure_starts_a_session_with_its_trace() -> None:
    guard, engine, _ = _guard()
    before = {"event_type": "loop.cycle", "occurred_at": "2026-12-19T03:40:00+00:00", "payload": {"n": 7}}
    diagnosed = guard.consider(_record("Directory not empty"), [before])
    assert diagnosed is not None
    assert len(engine.prompts) == 1
    text = engine.prompts[0]
    assert "loop.merge_failed" in text
    assert "pr:1633" in text
    assert "Directory not empty" in text
    assert '"n": 7' in text
    assert "refutable hypotheses" in text
    assert "cheapest check" in text


def test_the_diagnosis_records_the_fix_and_the_cause() -> None:
    guard, _, events = _guard()
    guard.consider(_record("Directory not empty"))
    assert events == [
        (
            DIAGNOSED,
            {
                "step": "loop.merge_failed",
                "subject": "pr:1633",
                "outcome": "Directory not empty",
                "state": "abc",
                "result": "pr",
                "ref": "2001",
                "cause": "the hunk folder is reused",
            },
        )
    ]


def test_an_issue_ending_and_an_unreadable_ending_are_told_apart() -> None:
    assert read_result('DIAGNOSIS: {"result": "issue", "ref": "7", "cause": "c"}') == ("issue", "7", "c")
    assert read_result("I could not tell") == ("none", "", "")
    assert read_result("DIAGNOSIS: {broken") == ("none", "", "")


def test_a_passing_cause_is_retried_without_a_diagnosis() -> None:
    guard, engine, events = _guard()
    errors = ("Read timed out", "HTTP 502 Bad Gateway", "API rate limit exceeded", "429 Too Many Requests")
    for error in errors:
        assert passing(error)
        assert guard.consider(_record(error)) is None
    assert engine.prompts == []
    assert events == []


def test_a_failure_is_diagnosed_once() -> None:
    guard, engine, _ = _guard()
    assert guard.consider(_record("Directory not empty")) is not None
    assert guard.consider(_record("Directory not empty")) is None
    assert len(engine.prompts) == 1


def test_a_restart_remembers_earlier_diagnoses_from_the_trace() -> None:
    first, _, events = _guard()
    first.consider(_record("Directory not empty"))
    name, payload = events[0]
    trace = [{"event_type": name, "occurred_at": "2026-12-19T04:00:00+00:00", "payload": payload}]
    second, engine, _ = _guard()
    assert second.replay([*trace, _record("Directory not empty")]) == []
    assert engine.prompts == []


def test_no_more_sessions_than_the_daily_limit() -> None:
    guard, engine, events = _guard(limit=2)
    for pr in ("1", "2", "3"):
        guard.consider(_record("boom", pr=pr))
    assert len(engine.prompts) == 2
    assert events[-1][0] == "failure.diagnosis_capped"
    assert guard.consider(_record("boom", pr="3", day="2026-12-20")) is not None


def test_the_loop_sink_passes_events_on_and_diagnoses_a_failure_once() -> None:
    guard, engine, events = _guard()
    passed: _Events = []
    sink = guard.watching(lambda name, payload: passed.append((name, payload)), lambda: "2026-12-19")
    sink("loop.picked", {"issue": "1633"})
    sink("loop.merge_failed", {"pr": "1633", "error": "hunk folder reused", "head": "abc"})
    sink("loop.merge_failed", {"pr": "1633", "error": "hunk folder reused", "head": "abc"})
    assert [name for name, _ in passed] == ["loop.picked", "loop.merge_failed", "loop.merge_failed"]
    assert len(engine.prompts) == 1
    assert "loop.picked" in engine.prompts[0]
    assert [name for name, _ in events] == [DIAGNOSED]


def test_the_instruction_names_the_branch_dev_org_merges() -> None:
    guard, engine, _ = _guard()
    guard.consider(_record("Directory not empty"))
    text = engine.prompts[0]
    assert "devorg/diagnosis-<issue>-<short cause>" in text
    assert "Do not use any other branch" in text


def test_the_instruction_names_the_labels_and_the_ready_check_for_an_issue() -> None:
    guard, engine, _ = _guard()
    guard.consider(_record("Directory not empty"))
    text = engine.prompts[0]
    for label in ("`type:delivery`", "`prio:N`", "`ready`"):
        assert label in text
    assert "dev-org ready-check" in text


def test_a_pr_on_the_named_branch_passes_the_merge_own_branch_rule() -> None:
    branch = BRANCH.replace("<issue>", "2084").replace("<short cause>", "tag-collision")
    assert pull_request_from_mapping({"number": "2100", "headRefName": branch}).is_own
    assert mergeable_branch(branch)
    assert not mergeable_branch("fix/keep-tag-collision")


def test_the_diagnosis_branch_rule_agrees_with_the_merge_model() -> None:
    # The diagnosis asks the branch rule directly (issue #4485); it must answer as the merge model does.
    for branch in ("devorg/diagnosis-4485-own", "roy/person-branch", ""):
        assert mergeable_branch(branch) == pull_request_from_mapping({"branch": branch}).is_own


def test_a_fix_on_a_branch_dev_org_would_not_merge_is_journaled() -> None:
    answer = 'DIAGNOSIS: {"result": "pr", "ref": "2051", "branch": "fix/keep-tag-collision", "cause": "c"}'
    guard, _, events = _guard(answer)
    guard.consider(_record("Directory not empty"))
    assert [name for name, _ in events] == [DIAGNOSED, UNMERGEABLE]
    assert events[1][1] == {"pr": "2051", "branch": "fix/keep-tag-collision", "step": "loop.merge_failed"}


_ISSUE = 'DIAGNOSIS: {"result": "issue", "ref": "2129", "cause": "c"}'


def _readiness_guard(reasons: list[str]) -> tuple[FailureDiagnosis, _Events, list[str]]:
    events: _Events = []
    asked: list[str] = []

    def readiness(number: str) -> list[str]:
        asked.append(number)
        return reasons

    guard = FailureDiagnosis(_Engine(_ISSUE), lambda n, p: events.append((n, p)), readiness=readiness)
    return guard, events, asked


def test_a_filed_issue_the_ready_check_refuses_is_journaled_with_its_reasons() -> None:
    guard, events, asked = _readiness_guard(["no `ready` label"])
    guard.consider(_record("Directory not empty"))
    assert asked == ["2129"]
    assert [name for name, _ in events] == [DIAGNOSED, NOT_READY]
    assert events[1][1] == {"issue": "2129", "reasons": ["no `ready` label"], "step": "loop.merge_failed"}


def test_a_filed_issue_that_is_ready_journals_nothing_more() -> None:
    guard, events, asked = _readiness_guard([])
    guard.consider(_record("Directory not empty"))
    assert asked == ["2129"]
    assert [name for name, _ in events] == [DIAGNOSED]


def test_a_fix_on_the_named_branch_and_an_issue_journal_nothing_more() -> None:
    guard, _, events = _guard()
    guard.consider(_record("Directory not empty"))
    issue, _, issue_events = _guard('DIAGNOSIS: {"result": "issue", "ref": "7", "cause": "c"}')
    issue.consider(_record("Directory not empty"))
    assert [name for name, _ in events] == [DIAGNOSED]
    assert [name for name, _ in issue_events] == [DIAGNOSED]


def _failed_delivery(issue: str) -> dict[str, object]:
    return {
        "event_type": "delivery.ci_red",
        "occurred_at": "2026-12-28T08:13:32+00:00",
        "payload": {"issue": f"GH-{issue}", "error": "the suite failed in tests/test_no_traceback.py"},
    }


def test_a_diagnosis_claims_its_issue_only_while_its_session_runs(tmp_path: Path) -> None:
    """The claim stands while the session works, and is gone once it ends (issue #5438)."""
    seen: list[dict[str, str]] = []

    class _Looking(_Engine):
        def diagnose(self, prompt: str) -> str:
            seen.append(diagnosis_wiring.diagnosing(tmp_path))
            return super().diagnose(prompt)

    diagnosis = FailureDiagnosis(_Looking(_FIX), lambda _n, _p: None)
    diagnosis.hold = diagnosis_wiring.claim_hold(tmp_path)

    assert diagnosis.consider(_failed_delivery("5378")) is not None
    assert list(seen[0]) == ["5378"]
    assert diagnosis_wiring.DIAGNOSIS_HOLDER in seen[0]["5378"]
    assert diagnosis_wiring.diagnosing(tmp_path) == {}


def test_a_crashed_diagnosis_session_releases_its_claim(tmp_path: Path) -> None:
    """A session that raises leaves no claim behind (issue #5438)."""

    class _Crashing(_Engine):
        def diagnose(self, prompt: str) -> str:
            raise RuntimeError(prompt[:10])

    diagnosis = FailureDiagnosis(_Crashing(""), lambda _n, _p: None)
    diagnosis.hold = diagnosis_wiring.claim_hold(tmp_path)

    with pytest.raises(RuntimeError):
        diagnosis.consider(_failed_delivery("5378"))
    assert diagnosis_wiring.diagnosing(tmp_path) == {}


def test_a_dead_diagnosis_claim_no_longer_blocks(tmp_path: Path) -> None:
    """A claim whose loop process died, as in a crash, holds nothing for the loop (issue #5438)."""
    attempt_claim.take(tmp_path, external_id="GH-5378", attempt_id="diagnosis-5378-1", pid=999_999_999)

    alive = diagnosis_wiring.diagnosing(tmp_path, alive=lambda _pid: True)
    assert alive == {"5378": "a flow diagnosis session, process 999999999"}
    assert diagnosis_wiring.diagnosing(tmp_path) == {}


_SDP = "src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet_sdp.py"


def _slice(number: str, files: str) -> dict[str, object]:
    body = f"## Why\n\nA cause.\n\n## Expected files\n\n- {files}\n\n## Depends on\n\n- nothing\n"
    return {"external_id": number, "body": body}


class _CauseBoard:
    """The board on 28.12 at 15.34 UTC: PR #5484 red, and issue #5486 open for its cause."""

    def __init__(self, comments: list[str], issues: list[dict[str, object]]) -> None:
        self.comments = comments
        self.issues = issues

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "5484", "branch": "devorg/5470-sdp", "body": "Part of #5100.\n\nCloses #5470"}]

    def recently_merged_prs(self) -> list[dict[str, object]]:
        return []

    def open_pr_for_issue(self, _external_id: str) -> dict[str, object] | None:
        return None

    def issue_comments(self, external_id: str) -> list[str]:
        return self.comments if external_id == "GH-5484" else []

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.issues


def _red_5484() -> dict[str, object]:
    return {
        "event_type": "delivery.ci_red",
        "occurred_at": "2026-12-28T15:34:00+00:00",
        "payload": {
            "pr": "5484",
            "head": "f00",
            "failing": ["test (3.14)"],
            "reasons": {"test (3.14)": [f"FAILED {_SDP}::test_no_new_sdp_break - small SDP break"]},
        },
    }


_COMMENTED = 'DIAGNOSIS: {"result": "commented", "ref": "5486", "cause": "small SDP breaks are refused"}'


def _known_guard(board: _CauseBoard, answer: str = _COMMENTED) -> tuple[FailureDiagnosis, _Engine, _Events]:
    guard, engine, events = _guard(answer)
    guard.known = diagnosis_wiring.cause_issue(lambda: board)
    return guard, engine, events


def test_the_28_12_red_pr_comments_on_the_issue_its_comment_links() -> None:
    """PR #5484's comment links open issue #5486 on the same test file, so nothing is filed (issue #5508)."""
    issues = [_slice(number, _SDP) for number in ("5470", "5486", "5490")] + [_slice("5100", "src/dev_org/")]
    board = _CauseBoard(["The cause is filed as issue #5486."], issues)
    guard, engine, events = _known_guard(board)

    done = guard.replay([_red_5484()])

    assert [(d.result, d.ref) for d in done] == [("commented", "5486")]
    assert "Do not file an issue" in engine.prompts[0]
    assert "gh issue comment 5486" in engine.prompts[0]
    assert "file an issue that states the cause" not in engine.prompts[0]
    assert [name for name, _ in events] == [DIAGNOSED]


def test_the_diagnosed_event_names_the_issue_it_commented_on() -> None:
    """``failure.diagnosed`` has result ``commented`` and the known issue as its ref (issue #5508)."""
    board = _CauseBoard([], [_slice("5486", _SDP)])
    answer = 'DIAGNOSIS: {"result": "comment", "ref": "#5486", "cause": "small SDP breaks"}'
    guard, _engine, events = _known_guard(board, answer)

    guard.consider(_red_5484())

    payload = dict(events)[DIAGNOSED]
    assert (payload["result"], payload["ref"], payload["cause"]) == ("commented", "5486", "small SDP breaks")


def test_an_open_issue_on_the_same_file_counts_without_a_link() -> None:
    """An open issue whose expected files hold the failing test carries the cause, unlinked (issue #5508)."""
    board = _CauseBoard([], [_slice("5486", "tests/test_other.py"), _slice("5487", _SDP)])
    guard, engine, _events = _known_guard(board)

    guard.consider(_red_5484())

    assert "gh issue comment 5487" in engine.prompts[0]


def test_a_red_pr_with_no_open_issue_for_its_files_files_as_before() -> None:
    """Neither the PR's own issue nor an epic it names holds back a new issue (issue #5508)."""
    board = _CauseBoard(["See issue #5100."], [_slice("5100", "src/dev_org/"), _slice("5470", _SDP)])
    guard, engine, _events = _known_guard(board, _FIX)

    done = guard.consider(_red_5484())

    assert done is not None
    assert done.result == "pr"
    assert "file an issue that states the cause" in engine.prompts[0]


def test_an_unreadable_board_names_no_known_issue() -> None:
    """A board that cannot be read leaves the diagnosis to file as before (issue #5508)."""

    def broken() -> _CauseBoard:
        down = "github is down"
        raise RuntimeError(down)

    assert diagnosis_wiring.cause_issue(broken)("5484", [_SDP]) == ""
