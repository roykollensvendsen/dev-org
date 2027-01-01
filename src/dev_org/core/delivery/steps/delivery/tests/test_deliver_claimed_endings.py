"""Every way a claimed delivery ends, pinned before the function is split (issue #2376).

The delivery runs through its real entry, which takes the issue's claim. The
runner's steps around one attempt are stand-ins, so each test reads the one
``delivery.ended`` event the delivery writes and what it raises: a ready pull
request, a draft, no change, an engine error and a refused workspace.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.merge.drafts import draft_retry

if TYPE_CHECKING:
    import pathlib

    import pytest

BRANCH = "devorg-t-GH-2376-endings"
NO_COMMIT = "the engine made no commit"
CRASHED = "the delivery ended without a completed PR: channel closed"


class _Gateway:
    """A gateway that only reads the issue's title."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue, named after its id."""
        return {"title": f"issue {external_id}"}


def _raise(error: BaseException) -> Any:
    """A stand-in that raises ``error``."""

    def call(*_args: object, **_kwargs: object) -> object:
        raise error

    return call


def _returning(result: object) -> Any:
    """A stand-in that returns ``result``."""
    return lambda *_args, **_kwargs: result


def _deliver(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, overrides: dict[str, object]
) -> tuple[list[dict[str, object]], Any]:
    """Deliver issue GH-2376 with stand-in steps; the events written and the result."""
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=tmp_path,
        gateway=_Gateway(),  # type: ignore[arg-type]
        engine=object(),  # type: ignore[arg-type]
        event_sink=events.append,
        scratch_root=tmp_path / "scratch",
    )
    runner.claims_root = tmp_path / "claims"
    stand_ins: dict[str, object] = {
        "_branch_for": _returning(BRANCH),
        "_ensure_clean_workspace": _returning(None),
        "_review_amendment": _returning(""),
        "_attempt_ledger": _returning(None),
        "_keep_partial_tag": _returning(""),
        "_preserve_aborted_worktree": _returning(""),
        "_step": "work",
    }
    for name, stand_in in (stand_ins | overrides).items():
        setattr(runner, name, stand_in)
    monkeypatch.setattr(draft_retry, "note_continued", _returning(None))
    try:
        result: object = runner.deliver(external_id="GH-2376", attempt_number=2)
    except DeliveryError as error:
        result = error
    return events, result


def _ended(events: list[dict[str, object]]) -> tuple[object, ...]:
    """The one ``delivery.ended`` event's step, reason, pull request and draft flag."""
    rows = [event for event in events if event.get("event_type") == "delivery.ended"]
    assert len(rows) == 1
    payload = rows[0]["payload"]
    assert isinstance(payload, dict)
    return payload["step"], payload["reason"], payload["pr"], payload["draft"], payload["attempt"]


def test_a_ready_pull_request_ends_opened(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An attempt that opened a ready PR ends at ``opened``, naming that PR."""
    summary = {"pr": "11", "draft": False}
    events, result = _deliver(tmp_path, monkeypatch, {"_run_attempt": _returning(summary)})
    assert result == summary
    assert _ended(events) == ("opened", "opened a pull request", "11", False, 2)


def test_a_draft_ends_opened_as_a_draft(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An attempt that opened a draft says so in its ending."""
    summary = {"pr": "12", "draft": True, "partial": True}
    events, result = _deliver(tmp_path, monkeypatch, {"_run_attempt": _returning(summary)})
    assert result == summary
    assert _ended(events) == ("opened", "opened a draft pull request", "12", True, 2)


def test_no_change_ends_at_its_step(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An attempt with no commit re-raises with the kept work noted, ending with no PR."""
    overrides = {
        "_run_attempt": _raise(DeliveryError(NO_COMMIT, reason="no_commit")),
        "_keep_partial_tag": _returning("tagged."),
        "_preserve_aborted_worktree": _returning("stashed."),
    }
    events, result = _deliver(tmp_path, monkeypatch, overrides)
    assert isinstance(result, DeliveryError)
    assert (str(result), result.reason) == (f"{NO_COMMIT} tagged. stashed.", "no_commit")
    assert _ended(events) == ("work", NO_COMMIT, None, False, 2)


def test_an_engine_error_ends_as_a_delivery_error(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash of the engine becomes a plain delivery error, ending with no PR."""
    overrides = {"_run_attempt": _raise(ConnectionError("channel closed"))}
    events, result = _deliver(tmp_path, monkeypatch, overrides)
    assert isinstance(result, DeliveryError)
    assert str(result) == CRASHED
    assert _ended(events) == ("work", CRASHED, None, False, 2)


def test_a_refused_workspace_ends_at_prepare(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A workspace that cannot be made ready ends at ``prepare`` before any attempt runs."""
    overrides = {
        "_ensure_clean_workspace": _raise(DeliveryError("the worktree is dirty")),
        "_run_attempt": _raise(AssertionError("no attempt may run")),
    }
    events, result = _deliver(tmp_path, monkeypatch, overrides)
    assert isinstance(result, DeliveryError)
    assert str(result) == "the worktree is dirty"
    assert _ended(events) == ("prepare", "the worktree is dirty", None, False, 2)
