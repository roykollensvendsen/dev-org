"""A refused pull request body leaves its reasons in the trace (issue #1278).

Issue #347 ended four times on "the pull request body fails the pr-body
check", and the check's fault lines reached only stderr. These tests show
that every refusal writes ``pr_body.refused`` with its fault lines, that the
body dev-org rebuilds itself passes the real check for every outcome, and
that a check which always refuses still ends the attempt as before.
"""

from __future__ import annotations

import pathlib
import subprocess
from contextlib import suppress
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin, PrFacts
from dev_org.model.board.lifecycle import AttemptOutcome, CriterionEvidence, attempt_outcome

ROOT = pathlib.Path(__file__).resolve().parents[7]

CHECKED = CriterionEvidence(n=1, text="The cart shows its total", evidence="Checked: test_total passed.")
UNCHECKED = CriterionEvidence(n=2, text="The cart shows its tax", evidence="Not checked: no test named.")

#: Every outcome dev-org can produce, by name.
OUTCOMES: dict[str, AttemptOutcome] = {
    "all-checked": attempt_outcome(evidence=(CHECKED,)),
    "some-unchecked": attempt_outcome(evidence=(CHECKED, UNCHECKED)),
    "partial": attempt_outcome(evidence=(CHECKED, UNCHECKED), partial_reason="budget expired"),
    "draft-checks-failed": attempt_outcome(evidence=(CHECKED,), checks_failed=True),
    "stopped": attempt_outcome(evidence=(CHECKED,), stopped=True),
    "no-criteria": attempt_outcome(),
}

VERIFICATION: dict[str, object] = {
    "ran_any": True,
    "results": [{"command": "dev-org check", "passed": True, "tail": []}],
}


class _Writer(PrBodyMixin):
    """The body writer alone, run in this repository so its own check is the real one."""

    engine_budget_s = 600
    engine_name = "claude"
    model = "opus"
    session_id = "s-1278"

    def __init__(self) -> None:
        """Start with no trace records."""
        self.events: list[dict[str, object]] = []

    def _now(self) -> datetime:
        return datetime(2026, 12, 17, 1, 45, tzinfo=UTC)

    def _emit(self, record: dict[str, object]) -> None:
        self.events.append(record)

    def _active_dir(self) -> pathlib.Path:
        return ROOT

    def _git(self, *args: str) -> str:
        del args
        return ""

    def _changed_paths(self, branch: str) -> list[str]:
        del branch
        return ["src/cart.py", "tests/test_cart.py"]

    def _commit_subjects(self, branch: str) -> list[str]:
        del branch
        return ["feat: Show the cart's total before checkout"]

    def rebuilt(self, outcome: AttemptOutcome) -> str:
        """The body dev-org rebuilds from its own record, with no engine report."""
        return self._pr_body(
            PrFacts(
                external_id="GH-347",
                branch="deliver/GH-347",
                title="The cart shows its total",
                verification=VERIFICATION,
                verified_head="abc1234",
                outcome=outcome,
                issue_body="## Acceptance criteria\n\n- [ ] 1. The cart shows its total\n",
            ),
            report=None,
            budget_s=600,
        )

    def faults(self, body: str) -> list[str]:
        """The real pr-body check's fault lines for ``body``."""
        return self._pr_body_faults(body)

    def mend(self, body: str) -> str:
        """Mend an engine body for issue GH-347 as the runner does."""
        return self._mended_pr_body(
            body,
            PrFacts(
                external_id="GH-347",
                branch="deliver/GH-347",
                title="The cart shows its total",
                verification=VERIFICATION,
                verified_head="abc1234",
                outcome=OUTCOMES["all-checked"],
            ),
            task=cast("Any", SimpleNamespace(id="task-1")),
            attempt=cast("Any", SimpleNamespace(id="attempt-1")),
        )


@pytest.mark.parametrize("name", list(OUTCOMES))
def test_the_rebuilt_body_passes_the_check_for_every_outcome(name: str) -> None:
    """AC2: the real pr-body check passes dev-org's own rebuilt body for each outcome."""
    writer = _Writer()

    assert writer.faults(writer.rebuilt(OUTCOMES[name])) == []


def test_a_refused_engine_body_is_traced_with_its_faults() -> None:
    """AC1: the engine's refused text writes ``pr_body.refused`` with issue, branch and faults."""
    writer = _Writer()

    body = writer.mend("## Why\nNo layout at all.\n")

    refused = [e for e in writer.events if e["event_type"] == "pr_body.refused"]
    assert len(refused) == 1
    payload = cast("dict[str, object]", refused[0]["payload"])
    assert payload["issue"] == "GH-347"
    assert payload["branch"] == "deliver/GH-347"
    assert payload["text"] == "engine"
    assert payload["faults"]
    assert writer.faults(body) == []


def _git(where: pathlib.Path, *args: str) -> str:
    """Run git in a folder and return stdout; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


REFUSING_CHECK = (
    "import sys\n"
    "print('BLOCK: the body opens on Why, not on the status line')\n"
    "print('BLOCK: no Made by: line')\n"
    "sys.exit(1)\n"
)


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A working copy whose own pr-body check refuses every body, with a bare origin."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    (work / "scripts").mkdir()
    (work / "scripts" / "check_pr_body.py").write_text(REFUSING_CHECK)
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-u", "origin", "main")
    return work


class _Gateway:
    """A gateway double that reads one issue and records any PR it is asked to open."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.opened: list[str] = []
        self.drafts: list[bool] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def open_pr(self, *, branch: str, body: str, **fields: object) -> str:
        """Record the PR and whether it opened as a draft."""
        del body
        self.opened.append(branch)
        self.drafts.append(bool(fields.get("draft")))
        return "PR-1"

    def find_pr(self, *, branch: str) -> str | None:
        """No PR is open."""
        del branch
        return None


class _Engine:
    """A stand-in engine that commits one docs change."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit one change."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / "docs.md").write_text("Docs.\n")
        _git(where, "add", ".")
        _git(where, "commit", "-m", "docs: Add a page of docs")
        return _git(where, "rev-parse", "HEAD").strip()


def test_a_check_that_always_refuses_traces_both_bodies_and_opens_a_draft(tmp_path: pathlib.Path) -> None:
    """Both refusals reach the trace with their fault lines, and the work opens as a draft (issue #2263)."""
    work = _repo(tmp_path)
    gateway = _Gateway()
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=work,
        gateway=cast("Any", gateway),
        engine=cast("Any", _Engine()),
        engine_budget_s=60,
        verify_commands=("true",),
        worktrees_root=tmp_path / "trees",
        event_sink=events.append,
    )

    with suppress(DeliveryError):  # the double gateway may stop the run after the PR opens
        runner.deliver(external_id="GH-347")

    assert gateway.drafts == [True]  # the work is kept as a draft, never lost (issue #2263)
    refused = [
        cast("dict[str, object]", e["payload"]) for e in events if e["event_type"] == "pr_body.refused"
    ]
    assert [p["text"] for p in refused] == ["engine", "rebuilt"]
    for payload in refused:
        assert payload["issue"] == "GH-347"
        assert payload["branch"]
        assert payload["faults"] == [
            "BLOCK: the body opens on Why, not on the status line",
            "BLOCK: no Made by: line",
        ]
    ended = [e for e in events if e["event_type"] == "delivery.ended"]
    assert str(cast("dict[str, object]", ended[-1]["payload"])["reason"]) == "opened a draft pull request"
