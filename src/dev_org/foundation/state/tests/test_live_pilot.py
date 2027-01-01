"""Live pilot, read-only: a real GitHub issue flows through dev-org's core.

This is the "live parts, no PR" half of the first pilot (docs/pilot.md): it
swaps the deterministic board double for the real, authenticated GitHub
read, and runs the core (task lifecycle, change frame, policy) over a real
issue from this repository. It opens no PR, makes no external write, and
calls no model, so it is safe to run on any machine that has `gh`
authenticated and network access.

Marked ``live`` and skipped without GitHub auth, so the default CI suite in
a fresh checkout does not depend on a network or a token. A spent API rate
limit also skips the probe (issue #507): the hub runs many deliveries from
one gh authentication, and a spent limit is the machine's condition, not
the code's. Run it with:

    DEVORG_LIVE_GITHUB=1 uv run python -m pytest src/dev_org/foundation/state/tests/test_live_pilot.py -m live
    -q

Without ``DEVORG_LIVE_GITHUB=1`` it never starts ``gh``, not even the auth
probe: the suite's GitHub guard refuses a real ``gh`` (issue #4809).

The default issue (63) and each repo's real open history exercise the same
path. The assertion is deliberately structural: the issue was fetched for
real, dispatched, and judged — not that any particular plan is correct.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime
from typing import NoReturn

import _github_guard
import pytest

from dev_org.core.generation.switch.change_frame import (
    ChangeFrame,
    ChangeProposal,
    PolicyController,
    PromotionService,
)
from dev_org.foundation.state.models import Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.lifecycle import IN_PROGRESS, TaskLifecycle

REPO = "roykollensvendsen/dev-org"
#: A real issue from this repo, closed when the range it tracked was merged.
ISSUE = 63


def _gh_authed() -> bool:
    """Whether an authenticated gh client is reachable right now."""
    # Asked at import time, so it must answer rather than raise: a machine
    # with no gh at all would otherwise stop the whole collection and no
    # test would run (issue #355).
    if not _github_guard.live_github_allowed() or shutil.which("gh") is None:
        return False
    probe = subprocess.run(
        ["gh", "auth", "status", "-h", "github.com"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,  # returncode carries the auth status; a non-zero is expected when not authed
    )
    return probe.returncode == 0


pytestmark = pytest.mark.skipif(not _gh_authed(), reason="gh is not installed or not authenticated")


def _rate_limited(output: str) -> bool:
    """Whether gh's words say the API rate limit is spent.

    gh reports a spent limit in its own words ("API rate limit already
    exceeded", "exceeded a secondary rate limit"), on either stream.
    """
    return "rate limit" in output.lower()


def _raise_or_skip(error: subprocess.CalledProcessError) -> NoReturn:
    """Skip the live probe on a spent rate limit; re-raise any other failure.

    A spent limit means the probe could not run at all, the same as a
    machine without gh auth: the suite skips it with the reason, so a red
    gate stays a code signal (issue #507). Any other gh failure still
    fails loudly — that is a real breakage to see.
    """
    output = f"{error.stdout or ''}\n{error.stderr or ''}"
    if _rate_limited(output):
        pytest.skip(f"GitHub rate limit reached: {output.strip()[:120]}")
    raise error


def _fetch_issue(repo: str, number: int) -> dict[str, str]:
    """Read one real issue over GitHub; skips when the rate limit is spent.

    Fails loudly on any other gh problem — a wrong repo or a broken auth
    is a real breakage to see.
    """
    try:
        probe = subprocess.run(
            ["gh", "issue", "view", str(number), "-R", repo, "--json", "title,labels"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except subprocess.CalledProcessError as error:
        _raise_or_skip(error)
    data = json.loads(probe.stdout)
    labels = [label["name"] for label in data.get("labels", [])]
    priority = "P0" if any(label == "priority:p0" for label in labels) else "P2"
    return {"external_id": f"GH-{number}", "title": data["title"], "priority": priority}


@pytest.mark.live
def test_a_real_issue_is_dispatched_and_judged_by_the_live_core() -> None:
    """A real GitHub issue moves through the lifecycle and a change proposal is approved."""
    store = InMemoryStore()
    clock = lambda: datetime.now(UTC)  # noqa: E731 - a live probe needs real time
    lifecycle = TaskLifecycle(store, clock)

    issue = _fetch_issue(REPO, ISSUE)
    task = Task(
        id=f"t-{ISSUE}",
        organization_id="o-1",
        project_id="p-1",
        external_id=issue["external_id"],
        title=issue["title"],
        priority=issue["priority"],  # type: ignore[arg-type]
    )
    store.save_task(task)
    lifecycle.dispatch(task)

    # The core really dispatched a real issue, and its change frame judges a
    # proposal over that issue's scope as within the pre-delegated frame.
    assert task.status == IN_PROGRESS
    proposal = ChangeProposal(
        change_id=f"chg-{ISSUE}",
        kind="evaluator",
        scope=issue["title"],
        rationale="live pilot: a real issue through the core",
        expected_effect="a valid proposal resolves",
        risk_class="low",
        author="pilot",
        expires_at=datetime.now(UTC),
        rollback_plan="no-op pilot",
    )
    controller = PolicyController(frame=ChangeFrame(version="1.0"))
    decision = controller.evaluate(proposal)
    promotion = PromotionService(controller=controller).activate(proposal)
    assert decision.decision == "approved"
    assert promotion.decision == "approved"

    # One lifecycle transition was recorded against the issue's task id.
    assert any(e.event_type == "task.dispatched" and e.task_id == task.id for e in store.events)


def test_a_spent_rate_limit_skips_the_live_probe() -> None:
    """Issue #507: a spent limit is the machine's condition, not the code's."""
    error = subprocess.CalledProcessError(
        1,
        ["gh", "issue", "view"],
        output="GraphQL: API rate limit already exceeded for user ID 1",
        stderr="",
    )
    with pytest.raises(pytest.skip.Exception):
        _raise_or_skip(error)


def test_another_gh_failure_still_fails_loudly() -> None:
    """Issue #507: only the spent limit skips; every other failure is seen."""
    error = subprocess.CalledProcessError(
        1,
        ["gh", "issue", "view"],
        output="",
        stderr="could not resolve to an issue",
    )
    with pytest.raises(subprocess.CalledProcessError):
        _raise_or_skip(error)
