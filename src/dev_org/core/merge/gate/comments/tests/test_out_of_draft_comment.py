"""A pull request says when dev-org took it out of draft (GIT-R20, issue #5661)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryError
from dev_org.core.delivery.steps.delivery.tests.test_draft_body_refreshed import (
    _failing_check,
    _repo,
    _StepEngine,
)
from dev_org.core.delivery.steps.delivery.tests.test_draft_promoted_on_pass import (
    _CheckedRunner,
    _GitHub,
    _passing_check,
)
from dev_org.core.merge.drafts import draft_promote, ready_on_ci
from dev_org.core.merge.gate.comments.out_of_draft import ChecksRun, render_out_of_draft

if TYPE_CHECKING:
    from pathlib import Path

CHECKED_AT = datetime(2026, 12, 2, 8, 29, tzinfo=UTC)
READY_AT = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)

LOCAL_COMMENT = """\
Out of draft at 09:31 CET: every criterion is now checked.
Needs you: nothing.

- Local checks at 09:29: passed. Criteria: 1 of 1, all checked.

<!-- devorg:out-of-draft -->
"""


class _Clock(datetime):
    """A clock that stands at the moment the draft turns ready."""

    @classmethod
    def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
        """The one moment."""
        del tz
        return READY_AT


@pytest.fixture(autouse=True)
def _stopped_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every draft here turns ready at the same moment."""
    monkeypatch.setattr(draft_promote, "datetime", _Clock)


class _Commented(_GitHub):
    """The fake GitHub with a list of open pull requests and comments, which it may refuse."""

    def __init__(self, refuse: str = "") -> None:
        """Start without comments."""
        super().__init__(refuse)
        self.comments: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        """Each open pull request and whether it is a draft."""
        return [{"number": pr, "draft": draft} for pr, draft in self.drafts.items()]

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Keep the comment, unless refused."""
        if self.refuse == "comment":
            msg = "403 comment refused"
            raise RuntimeError(msg)
        self.comments.append((external_id, body))


def _deliver(tmp_path: Path, gateway: _Commented, engine: _StepEngine, check: str) -> dict[str, Any]:
    """One attempt on the shared repository, its local checks ending at 09:29."""
    runner = _CheckedRunner(
        workspace=tmp_path / "work",
        gateway=cast("Any", gateway),
        engine=cast("Any", engine),
        engine_budget_s=60,
        verify_commands=(check,),
        worktrees_root=tmp_path / "trees",
        now=lambda: CHECKED_AT,
    )
    return cast("dict[str, Any]", runner.deliver(external_id="GH-1158"))


def _kept_draft(tmp_path: Path, gateway: _Commented) -> tuple[str, _StepEngine]:
    """The draft a failed first attempt leaves, and the engine that made it."""
    _repo(tmp_path)
    engine = _StepEngine()
    pr = str(_deliver(tmp_path, gateway, engine, _failing_check(tmp_path, "test_first"))["pr"])
    assert gateway.drafts[pr] is True
    assert gateway.comments == []
    return pr, engine


def test_a_draft_turned_ready_gets_the_pages_comment_once(tmp_path: Path) -> None:
    """AC1: the attempt that turns the draft ready leaves exactly the page's comment."""
    gateway = _Commented()
    pr, engine = _kept_draft(tmp_path, gateway)

    _deliver(tmp_path, gateway, engine, _passing_check(tmp_path))

    assert gateway.drafts[pr] is False
    assert gateway.comments == [(pr, LOCAL_COMMENT)]


def test_a_draft_ci_passed_names_ci_as_the_checks() -> None:
    """A draft whose local run failed says CI passed, never that the local checks did."""
    gateway = _Commented()
    gateway.drafts["7"] = True
    draft = ready_on_ci.WaitingDraft(
        pr="7", head="abc", criteria={"1": "tests/test_x.py::test_one"}, closing_line="Closes #5"
    )

    assert draft_promote.promote(gateway, pr="7", body=ready_on_ci.ready_body(draft)) is None

    expected = LOCAL_COMMENT.replace("Local checks at 09:29", "CI checks at 09:31")
    assert gateway.comments == [("7", expected)]


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ("## Acceptance criteria\n\n- [x] 1. One.\n- [ ] 2. Two.\n\n## Other\n\n- [x] no", "1 of 2 checked"),
        ("## Intent\n\n- [x] not a criterion\n", "none listed"),
    ],
)
def test_a_text_without_every_tick_never_claims_every_criterion(body: str, count: str) -> None:
    comment = render_out_of_draft(when=READY_AT, checks=ChecksRun("CI checks", READY_AT), body=body)

    assert comment.startswith("Out of draft at 09:31 CET: the checks allow it.\n")
    assert f"Criteria: {count}.\n" in comment


def test_a_refused_step_and_a_second_pass_add_no_comment(tmp_path: Path) -> None:
    """AC2: a refusal keeps the draft silent, and a pass over a ready pull request adds nothing."""
    gateway = _Commented(refuse="ready")
    pr, engine = _kept_draft(tmp_path, gateway)
    passing = _passing_check(tmp_path)
    with pytest.raises(DeliveryError, match="stays a draft"):
        _deliver(tmp_path, gateway, engine, passing)
    assert gateway.drafts[pr] is True
    assert gateway.comments == []

    gateway.refuse = ""
    _deliver(tmp_path, gateway, engine, passing)
    assert len(gateway.comments) == 1

    _deliver(tmp_path, gateway, engine, passing)
    assert gateway.drafts[pr] is False
    assert len(gateway.comments) == 1


def test_a_refused_comment_leaves_the_pull_request_ready(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """AC3: the delivery ends as complete, the pull request stays ready, and the log says why."""
    gateway = _Commented(refuse="comment")
    pr, engine = _kept_draft(tmp_path, gateway)

    result = _deliver(tmp_path, gateway, engine, _passing_check(tmp_path))

    assert result["pr"] == pr
    assert result["complete"] is True
    assert gateway.drafts[pr] is False
    assert gateway.comments == []
    assert "403 comment refused" in caplog.text
