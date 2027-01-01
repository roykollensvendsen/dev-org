"""Every way a delivery can end writes one ``delivery.ended`` event (t-GH-851).

On 14 December five different faults each stopped a delivery with "result 1"
and nothing else in the trace, the watch log or the issue — tests that read
the operator's settings, a full ``/tmp``, a lost shared checkout, drafts the
pull request rules refused, and a push refused over an old branch. Each took
close to an hour to find because the delivery said nothing when it ended.
This test runs every delivery ending with a test double and fails if any one
of them ends without writing the event, so a new ending cannot become silent.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.adapters.agents.protocol import DeliveryPartialError, ModelUnknownError
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.endings import finalize_merged
from dev_org.model.board.lifecycle import AttemptOutcome, CriterionEvidence, attempt_outcome
from dev_org.service.journal.sinks.loop_journal import journal_delivery_ended
from dev_org.service.journal.sinks.records import log_record_for as _log_record_for
from dev_org.service.loop import service
from dev_org.service.loop.service import read_trace_records

if TYPE_CHECKING:
    from dev_org.core.delivery.steps.delivery.ports import DeliveryGateway


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in the working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def _git_out(where: pathlib.Path, *args: str) -> str:
    """Run git in the working copy and return stdout."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


class _Git:
    """A git double: publishes a branch and opens one PR per branch."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}
        self.drafts: dict[str, bool] = {}
        self.tags: list[tuple[str, str]] = []
        self.closed: list[str] = []

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del title, body, labels
        existing = self.find_pr(branch=branch)
        if existing is not None:
            return existing
        number = f"PR-{len(self.prs) + 1}"
        self.prs[branch] = number
        self.drafts[branch] = draft
        return number

    def find_pr(self, *, branch: str) -> str | None:
        """The PR for a branch, or None."""
        return self.prs.get(branch)

    def mark_pr_ready(self, pr: str) -> None:
        """Clean a draft flag (unused in these ending tests)."""
        del pr

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Record a label removal (unused in these ending tests)."""
        del pr, labels

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Tag the head, close the draft, and record the release."""
        del head_sha
        tag = f"partial/{issue}/t{len(self.tags) + 1}"
        self.tags.append((tag, branch))
        self.closed.append(pr)
        self.prs = {b: n for b, n in self.prs.items() if n != pr}
        return tag


class _Gateway:
    """A gateway double: reads one issue and hands PRs to the git double."""

    def __init__(self, git: _Git) -> None:
        """Bind the gateway to its git double."""
        self.git = git

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def open_pr(  # noqa: PLR0913 - mirrors the runner's gateway contract
        self,
        *,
        actor: str,
        task_id: str,
        branch: str,
        title: str,
        body: str,
        draft: bool,
        labels: tuple[str, ...],
    ) -> str:
        """Record and open one PR through the git double."""
        del actor, task_id
        return self.git.open_pr(branch=branch, title=title, body=body, draft=draft, labels=labels)

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft out of draft through the git double."""
        self.git.mark_pr_ready(pr)

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Remove labels through the git double."""
        self.git.remove_pr_labels(pr, labels)


class _ReleasingGateway(_Gateway):
    """A gateway double that can also preserve and release a partial PR."""

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Route a partial release to the git double."""
        return self.git.release_partial_pr(pr=pr, branch=branch, head_sha=head_sha, issue=issue)


class _CommittingEngine:
    """An engine that makes a real commit and returns its sha."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Write a small change and commit it, returning the sha."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        marker = where / "docs" / "delivery-proof.md"
        if not marker.exists():
            marker.write_text("Proof of a real delivery.\n")
            _git(where, "add", "docs/delivery-proof.md")
            _git(where, "commit", "-m", "docs: Prove the end-to-end delivery")
        return _git_out(where, "rev-parse", "HEAD").strip()


class _PartialEngine:
    """An engine that ran out of time: it committed work but did not finish."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Signal a partial delivery, carrying the commit it produced."""
        del task, attempt, mandate, budget, workspace
        message = "partial-head-sha"
        raise DeliveryPartialError(message, reason="the delivery ran out of time")


class _UnknownModelEngine:
    """An engine whose provider refuses the chosen model."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Refuse the model, ending the delivery before any PR."""
        del task, attempt, mandate, budget, workspace
        message = "the provider does not know the model 'ergo-1.0'"
        raise ModelUnknownError(message)


class _CrashingEngine:
    """An engine that dies mid-run, an abort's signature (a connection drop)."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Die with a generic exception, as a dropped engine channel would."""
        del task, attempt, mandate, budget, workspace
        message = "engine channel closed mid-work"
        raise ConnectionError(message)


def _runner(
    workspace: pathlib.Path,
    *,
    engine: object,
    git: _Git,
    releasing: bool = False,
) -> tuple[DeliveryRunner, list[dict[str, object]]]:
    """A runner bound to a git double, a gateway double and a capturing sink."""
    events: list[dict[str, object]] = []
    gateway = _ReleasingGateway(git) if releasing else _Gateway(git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=engine,  # type: ignore[arg-type] - the engine doubles satisfy the protocol
        engine_budget_s=30,
        event_sink=events.append,
    )
    return runner, events


def _ended(events: list[dict[str, object]]) -> list[dict[str, object]]:
    """The ``delivery.ended`` events a delivery wrote."""
    return [e for e in events if e.get("event_type") == "delivery.ended"]


def test_every_ending_writes_exactly_one_delivery_ended_event(
    workspace: pathlib.Path,
) -> None:
    """AC2: a delivery that opens a PR ends with one ``delivery.ended`` event.

    The normal, successful ending must write the event naming the issue, the
    PR, the step and the attempt, so a new ending that opens a PR but stays
    silent is caught by this test.
    """
    git = _Git()
    runner, events = _runner(workspace, engine=_CommittingEngine(), git=git)

    result = runner.deliver(external_id="GH-77")

    assert result["pr"] == "PR-1"
    ended = _ended(events)
    assert len(ended) == 1  # exactly one ending line, never two
    payload = ended[-1]["payload"]
    assert payload["issue"] == "GH-77"
    assert payload["pr"] == "PR-1"
    assert payload["pr_opened"] is True
    assert payload["step"] == "opened"
    assert isinstance(payload["attempt"], int)
    assert payload["attempt"] >= 1


def test_a_closed_draft_ends_with_the_release_said_in_same_event(
    workspace: pathlib.Path,
) -> None:
    """AC1: a partial draft that is closed says so in the same ``delivery.ended``.

    A draft release preserves the work and closes the draft, so the issue
    stays eligible; the single ending event must name the PR and that the
    draft was released.
    """
    git = _Git()
    runner, events = _runner(workspace, engine=_PartialEngine(), git=git, releasing=True)

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    assert git.closed == ["PR-1"]  # the draft PR was closed
    assert git.tags  # a stable tag preserves the work
    ended = _ended(events)
    assert len(ended) == 1
    payload = ended[-1]["payload"]
    assert payload["draft"] is True
    assert payload["draft_released"] is True
    assert payload["draft_kept"] is False
    assert payload["pr"] == "PR-1"
    assert payload["pr_opened"] is True


def test_a_kept_draft_says_so_in_the_same_event(
    workspace: pathlib.Path,
) -> None:
    """AC1: a partial draft that cannot be released says so, without a guess.

    A gateway that cannot release (no ``release_partial_pr`` contract) leaves
    the draft open for the merge gate; the ``delivery.ended`` event must say
    the draft was kept, not released.
    """
    git = _Git()
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=_Gateway(git),
        engine=_PartialEngine(),  # type: ignore[arg-type]
        engine_budget_s=30,
        event_sink=events.append,
    )
    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    assert git.closed == []  # without the release step the draft stays open
    ended = _ended(events)
    assert len(ended) == 1
    payload = ended[-1]["payload"]
    assert payload["draft"] is True
    assert payload["draft_kept"] is True
    assert payload["draft_released"] is False
    assert payload["pr"] == "PR-1"


def test_a_failure_before_any_pr_ends_with_pull_request_none(
    workspace: pathlib.Path,
) -> None:
    """AC1: a delivery that gives up before a PR names that none was opened.

    An unknown model refuses the delivery; the runner raises, but still writes
    one ``delivery.ended`` event whose reason says what happened and whose PR
    is ``None``.
    """
    git = _Git()
    runner, events = _runner(workspace, engine=_UnknownModelEngine(), git=git)

    with pytest.raises(DeliveryError, match=r"^stopped: .*\(model_unknown\)"):
        runner.deliver(external_id="GH-77")

    assert git.prs == {}  # no PR was opened
    ended = _ended(events)
    assert len(ended) == 1
    payload = ended[-1]["payload"]
    assert payload["pr"] is None
    assert payload["pr_opened"] is False
    assert "model_unknown" in payload["reason"]
    assert isinstance(payload["step"], str)
    assert payload["step"]
    assert isinstance(payload["attempt"], int)
    assert payload["attempt"] >= 1


def test_a_crash_still_ends_with_the_event(
    workspace: pathlib.Path,
) -> None:
    """AC1: a crash (a dropped engine channel) still writes the event.

    A generic exception is not a DeliveryError; the runner must still end with
    exactly one ``delivery.ended`` event naming that no pull request opened.
    """
    git = _Git()
    runner, events = _runner(workspace, engine=_CrashingEngine(), git=git)

    with pytest.raises(DeliveryError, match=r"ended without a completed PR"):
        runner.deliver(external_id="GH-77")

    assert git.prs == {}
    ended = _ended(events)
    assert len(ended) == 1
    assert ended[-1]["payload"]["pr"] is None
    assert ended[-1]["payload"]["pr_opened"] is False


def test_a_retry_counts_up_and_names_how_the_last_attempt_ended(
    workspace: pathlib.Path,
) -> None:
    """AC1/AC3: a second attempt carries its ordinal and the prior ending.

    When the same issue's delivery is tried again, ``delivery.ended`` records
    attempt two, and the loop-named ``loop.picked`` records that the previous
    attempt failed — so the watch tells a retry from a new start.
    """
    git = _Git()
    events: list[dict[str, object]] = []

    # First attempt: an engine that fails, so there is no PR.
    first = DeliveryRunner(
        workspace=workspace,
        gateway=_Gateway(git),
        engine=_UnknownModelEngine(),  # type: ignore[arg-type]
        engine_budget_s=30,
        event_sink=events.append,
    )
    with pytest.raises(DeliveryError):
        first.deliver(external_id="GH-77", attempt_number=1)
    first_ended = _ended(events)
    assert len(first_ended) == 1
    assert first_ended[-1]["payload"]["attempt"] == 1
    assert first_ended[-1]["payload"]["pr_opened"] is False

    # Second attempt: it commits and opens a PR, attempt two.
    second = DeliveryRunner(
        workspace=workspace,
        gateway=_Gateway(git),
        engine=_CommittingEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )
    second.deliver(external_id="GH-77", attempt_number=2)
    ended = _ended(events)
    assert len(ended) == 2
    second_payload = ended[-1]["payload"]
    assert second_payload["attempt"] == 2
    assert second_payload["pr_opened"] is True


def test_a_delivery_that_ends_before_the_runner_still_writes_the_event() -> None:
    """AC1: a pre-run ending (a lease refused, a lost checkout) is journaled.

    The entry's own ``journal_delivery_ended`` writes the same
    ``delivery.ended`` shape for an ending before the engine starts, so a job
    that gives up without reaching the runner is never silent either.
    """
    journal_delivery_ended("GH-99", "the shared checkout is gone")

    trace = service.CONFIG_DIR / "follow.jsonl"  # the patched config dir a test writes to
    records = read_trace_records(trace) if trace.exists() else []
    ended = [r for r in records if r.get("event_type") == "delivery.ended"]
    assert len(ended) == 1
    payload = ended[-1]["payload"]
    assert payload["issue"] == "GH-99"
    assert payload["pr"] is None
    assert payload["pr_opened"] is False
    assert payload["step"] == "start"
    assert "gone" in payload["reason"]


def test_follow_renders_a_delivery_ended_as_one_line() -> None:
    """AC1: ``dev-org follow`` shows a ``delivery.ended`` as one log line.

    The followed event translates into the log page's ``delivery.finished``
    record naming the reason and the pull request, so the watch sees a single
    ending line instead of a quiet "result 1".
    """
    record = {
        "event_type": "delivery.ended",
        "task_id": "t-GH-7",
        "occurred_at": "2026-12-14T10:00:00Z",
        "payload": {
            "issue": "GH-7",
            "reason": "the local checks failed",
            "step": "verified",
            "attempt": 1,
            "pr": None,
            "pr_opened": False,
        },
    }
    line = _log_record_for(record)
    assert line is not None
    assert line.event_type == "delivery.finished"
    assert line.payload["reason"] == "the local checks failed"
    assert line.payload["outcome"] == "failed"


class _FinalizeGateway:
    """A gateway double for a merged delivery: one issue, every update recorded."""

    def __init__(self, issue: dict[str, object]) -> None:
        """Hold the issue the board returns."""
        self.issue = issue
        self.updates: list[tuple[str, dict[str, object]]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        del external_id
        return self.issue

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record one update call."""
        self.updates.append((external_id, fields))


_CRITERIA_BODY = "## Acceptance criteria\n- [ ] the evidence test passes\n"


def _checked_outcome() -> AttemptOutcome:
    """A delivery record with one checked criterion."""
    return attempt_outcome(
        evidence=(
            CriterionEvidence(n=1, text="the evidence test passes", evidence="Checked: `test_x` passed."),
        )
    )


def _finalize(
    issue: dict[str, object], outcome: AttemptOutcome
) -> tuple[dict[str, object], _FinalizeGateway]:
    """Settle a merged delivery against a recording gateway."""
    gateway = _FinalizeGateway(issue)
    changed = finalize_merged(
        cast("DeliveryGateway", gateway), external_id="GH-7", pr="PR-9", outcome=outcome
    )
    return changed, gateway


def test_settling_an_open_ready_issue_closes_relabels_and_ticks_in_one_call() -> None:
    """An open, ready issue is closed, loses ready and gets its box ticked at once."""
    issue: dict[str, object] = {"state": "OPEN", "labels": ["ready", "x"], "body": _CRITERIA_BODY}
    changed, gateway = _finalize(issue, _checked_outcome())
    assert changed == {"pr": "PR-9", "closed": True, "dropped_ready": True, "ticked": 1}
    assert len(gateway.updates) == 1
    external_id, fields = gateway.updates[0]
    assert external_id == "GH-7"
    assert fields["state"] == "closed"
    assert fields["labels"] == ("x",)
    assert "- [x] the evidence test passes" in str(fields["body"])


def test_settling_an_already_closed_issue_leaves_its_state_alone() -> None:
    """A closed issue without ready is only ticked; its state is not sent again."""
    issue: dict[str, object] = {"state": "CLOSED", "labels": ("x",), "body": _CRITERIA_BODY}
    changed, gateway = _finalize(issue, _checked_outcome())
    assert changed == {"pr": "PR-9", "closed": False, "dropped_ready": False, "ticked": 1}
    assert [set(fields) for _, fields in gateway.updates] == [{"body"}]


def test_settling_an_issue_already_settled_makes_no_gateway_call() -> None:
    """A closed issue with nothing to tick and no ready label is left untouched."""
    issue: dict[str, object] = {"state": "closed", "labels": None, "body": None}
    changed, gateway = _finalize(issue, attempt_outcome())
    assert changed == {"pr": "PR-9", "closed": False, "dropped_ready": False, "ticked": 0}
    assert gateway.updates == []


def test_settling_an_issue_whose_criteria_changed_closes_without_ticking() -> None:
    """Changed criteria tick nothing; an issue with no state counts as open."""
    issue: dict[str, object] = {"labels": [], "body": "## Acceptance criteria\n- [ ] other\n"}
    changed, gateway = _finalize(issue, _checked_outcome())
    assert changed == {"pr": "PR-9", "closed": True, "dropped_ready": False, "ticked": 0}
    assert gateway.updates == [("GH-7", {"state": "closed"})]


def test_a_refused_tick_still_closes_and_drops_ready_in_one_call() -> None:
    """When ticking is refused, the other two steps still land together."""
    issue: dict[str, object] = {
        "state": "OPEN",
        "labels": ["ready", "x"],
        "body": "## Acceptance criteria\n- [ ] other\n",
    }
    changed, gateway = _finalize(issue, _checked_outcome())
    assert changed == {"pr": "PR-9", "closed": True, "dropped_ready": True, "ticked": 0}
    assert gateway.updates == [("GH-7", {"state": "closed", "labels": ("x",)})]


def test_settling_through_a_gateway_that_cannot_update_fails() -> None:
    """A gateway without the update step is refused before anything is read."""
    with pytest.raises(DeliveryError, match="cannot finalize"):
        finalize_merged(
            cast("DeliveryGateway", object()), external_id="GH-7", pr="PR-9", outcome=attempt_outcome()
        )
