"""The order of steps in one delivery attempt, pinned before it is split up (issue #2352).

Every step the attempt calls is a recording stand-in, so each test reads the
steps one attempt takes, in order, and the end it reaches: a ready pull
request, a kept draft, an engine error, or a draft released with a split mark.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.test_collection_error_reason import LOCAL_COLLECTION

from dev_org.adapters.agents.protocol import DeliveryPartialError, EngineError
from dev_org.core.delivery.steps.delivery import attempt as attempt_module
from dev_org.core.delivery.steps.delivery import collect_first
from dev_org.core.delivery.steps.delivery.attempt import AttemptMixin
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, OUTCOME_FAILED, OUTCOME_PARTIAL

if TYPE_CHECKING:
    from collections.abc import Mapping

BRANCH = "devorg-t-GH-2352-order"


def _recorded(steps: list[str], name: str, result: object = None) -> Any:
    """A stand-in that notes ``name`` in ``steps`` and returns ``result``."""

    def call(*_args: object, **_kwargs: object) -> object:
        steps.append(name)
        return result

    return call


class _Engine:
    """An engine that commits, or raises the error it was given."""

    def __init__(self, steps: list[str], error: Exception | None) -> None:
        self.steps = steps
        self.error = error

    def deliver_issue(self, **_kwargs: object) -> str:
        self.steps.append("engine")
        if self.error is not None:
            raise self.error
        return "c0ffee"


class _Runner(AttemptMixin):
    """An attempt whose every step only notes its own name."""

    def __init__(self, steps: list[str], error: Exception | None, continued: str | None) -> None:
        self.steps = steps
        doubles: dict[str, object] = {
            "engine": _Engine(steps, error),
            "gateway": object(),
            "_git": object(),
            "_opens_as_draft": self._draft_as_given,
            "_now": lambda: datetime(2026, 12, 2, tzinfo=UTC),
        }
        for name, double in doubles.items():
            setattr(self, name, double)
        self._continued_pr = continued
        self._attempt_number = 1
        self.operator_login = None  # no login: no comment reaches the engine (BOARD-R12)
        self.engine_budget_s = 30
        self.events: list[dict[str, object]] = []
        names = (
            "_expect_tests",
            "_record_checks_time_reserve",
            "_emit_engine_error",
            "_record_session_usage",
            "_note_report_unread",
            "_retrail",
            "_check_environment",
            "_push",
            "_record_checks_measured",
            "_mark_waiting_for_split",
        )
        for name in names:
            setattr(self, name, _recorded(steps, name))
        results: dict[str, object] = {
            "architecture_directive": "",
            "_active_dir": pathlib.Path(),
            "_engine_work_budget_s": 30,
            "_read_engine_report": None,
            "_rebase_host": object(),
            "_head": "beef",
            "_history": object(),
            "_changed_paths": [],
            "_mending": object(),
            "_lint_first": False,
            "_verify": {"results": []},
            "_criterion_evidence": object(),
            "_unwired": None,
            "_prove_fix": "",
            "_pr_body": "body",
            "_mended_pr_body": "body",
            "_pr_title": "title",
            "_release_partial_if_capable": "partial/GH-2352",
        }
        for name, result in results.items():
            setattr(self, name, _recorded(steps, name, result))

    def _draft_as_given(self, *, draft: bool) -> bool:
        self.steps.append("_opens_as_draft")
        return draft

    def _emit(self, record: dict[str, object]) -> None:
        self.steps.append(f"emit:{record['event_type']}")
        self.events.append(record)


def _patch_module(monkeypatch: pytest.MonkeyPatch, steps: list[str], outcome: object, *, kept: bool) -> None:
    """Swap every module-level step the attempt calls for a recording stand-in."""
    stand_ins: dict[str, object] = {
        "module_brief": _recorded(steps, "module_brief", ""),
        "retry_failures": SimpleNamespace(
            note=_recorded(steps, "retry.note", ""),
            save=_recorded(steps, "retry.save"),
            clear=_recorded(steps, "retry.clear"),
        ),
        "rebase": SimpleNamespace(rebase_onto_main=_recorded(steps, "rebase")),
        "on_main": SimpleNamespace(
            Branch=_recorded(steps, "on_main.facts"),
            end_on_main=_recorded(steps, "on_main.end"),
            ON_MAIN="on-main",
        ),
        "history_rewrite": SimpleNamespace(
            expunge_changelog_edits=_recorded(steps, "expunge_changelog"),
            mend_delivery_messages=_recorded(steps, "mend_messages"),
        ),
        "refuse_strays": _recorded(steps, "refuse_strays"),
        "collect_first": SimpleNamespace(refuse_broken_collection=_recorded(steps, "collect_first")),
        "rewrite_generated": _recorded(steps, "rewrite_generated"),
        "hand_back_red_checks": _recorded(steps, "hand_back_red_checks", {"results": []}),
        "attempt_outcome": _recorded(steps, "attempt_outcome", outcome),
        "reread_note": _recorded(steps, "reread_note", ""),
        "stop_after_merge": _recorded(steps, "stop_after_merge"),
        "Opening": _recorded(steps, "opening"),
        "open_reviewed_pr": _recorded(steps, "open_pr", ("17", "body")),
        "record_actual_files": _recorded(steps, "record_actual_files"),
        "require_ready": _recorded(steps, "require_ready"),
        "draft_body": SimpleNamespace(
            kept_facts=_recorded(steps, "draft.kept_facts", {}),
            refresh=_recorded(steps, "draft.refresh"),
        ),
        "draft_retry": SimpleNamespace(
            stays_open=_recorded(steps, "draft.stays_open", kept),
            keep_open=_recorded(steps, "draft.keep_open"),
        ),
        "ci_budget": SimpleNamespace(spent=_recorded(steps, "ci_budget.spent", result=False)),
        "released_split": SimpleNamespace(mark=_recorded(steps, "split.mark")),
    }
    for name, stand_in in stand_ins.items():
        monkeypatch.setattr(attempt_module, name, stand_in)


def _attempt(runner: _Runner) -> dict[str, object]:
    task = Task(id="t-GH-2352", organization_id="o", project_id="p", external_id="GH-2352", title="t")
    return runner._run_attempt(  # noqa: SLF001 - the test drives one attempt through its steps
        external_id="GH-2352",
        title="t",
        issue={"body": "b"},
        task=task,
        attempt=Attempt(id="a-1", task_id=task.id),
        branch=BRANCH,
    )


START = [
    "module_brief",
    "retry.note",
    "_expect_tests",
    "_engine_work_budget_s",
    "_record_checks_time_reserve",
    "engine",
]
TO_OPENED = [
    "_record_session_usage",
    "_read_engine_report",
    "_note_report_unread",
    "_rebase_host",
    "_head",
    "rebase",
    "on_main.facts",
    "on_main.end",
    "_history",
    "expunge_changelog",
    "_changed_paths",
    "refuse_strays",
    "_active_dir",
    "rewrite_generated",
    "_retrail",
    "_mending",
    "_history",
    "mend_messages",
    "_check_environment",
    "collect_first",
    "_push",
    "_lint_first",
    "_verify",
    "hand_back_red_checks",
    "_head",
    "_record_checks_measured",
    "_criterion_evidence",
    "attempt_outcome",
    "_unwired",
    "_prove_fix",
    "reread_note",
    "_pr_body",
    "_mended_pr_body",
    "_opens_as_draft",
    "stop_after_merge",
    "_active_dir",
    "opening",
    "_pr_title",
    "open_pr",
    "_changed_paths",
    "record_actual_files",
    "require_ready",
]


def _run(
    monkeypatch: pytest.MonkeyPatch,
    outcome: object,
    *,
    kept: bool = False,
    error: Exception | None = None,
) -> tuple[list[str], _Runner, dict[str, object]]:
    steps: list[str] = []
    _patch_module(monkeypatch, steps, outcome, kept=kept)
    runner = _Runner(steps, error, continued=None)
    result = _attempt(runner)
    return steps, runner, result


def _outcome(kind: str, *, draft: bool) -> SimpleNamespace:
    return SimpleNamespace(kind=kind, draft=draft, labels=(), complete=kind == OUTCOME_COMPLETE)


def test_a_ready_attempt_opens_its_pull_request_and_ends_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    steps, runner, result = _run(monkeypatch, _outcome(OUTCOME_COMPLETE, draft=False))
    assert steps == _order(["draft.refresh", "emit:pr.opened"])
    assert runner.events[-1]["payload"] == {
        "pr": "17",
        "issue": "GH-2352",
        "branch": BRANCH,
        "attempt": 1,
        "draft": False,
    }
    assert result["outcome"] == OUTCOME_COMPLETE
    assert result["draft"] is False
    assert runner._step == "opened"  # noqa: SLF001 - the step the attempt last reached


def _order(tail: list[str]) -> list[str]:
    """The steps up to the pull request's opening, then ``tail``."""
    return [*_head_steps(), *TO_OPENED, *tail]


def _head_steps() -> list[str]:
    """The steps from the mandate to the engine's run."""
    return ["architecture_directive", "_active_dir", *START[:-1], "_active_dir", START[-1]]


def test_a_draft_attempt_stays_open_for_another_try(monkeypatch: pytest.MonkeyPatch) -> None:
    steps, runner, result = _run(monkeypatch, _outcome(OUTCOME_FAILED, draft=True), kept=True)
    tail = [
        "_changed_paths",
        "draft.kept_facts",
        "draft.refresh",
        "emit:pr.opened",
        "draft.stays_open",
        "ci_budget.spent",
        "draft.keep_open",
        "retry.save",
    ]
    assert steps == _order(tail)
    assert runner.events[-1]["payload"]["draft"] is True  # type: ignore[index]
    assert runner._draft_kept is True  # noqa: SLF001 - the attempt's own mark for a kept draft
    assert result["draft"] is True


def test_an_engine_error_ends_the_attempt_before_any_pull_request(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(DeliveryError, match="the engine could not deliver: broke"):
        _run(monkeypatch, _outcome(OUTCOME_FAILED, draft=True), error=EngineError("broke"))
    steps: list[str] = []
    _patch_module(monkeypatch, steps, _outcome(OUTCOME_FAILED, draft=True), kept=False)
    with pytest.raises(DeliveryError):
        _attempt(_Runner(steps, EngineError("broke"), continued=None))
    assert steps == [*_head_steps(), "_emit_engine_error", "_record_session_usage"]


def test_a_partial_attempt_is_released_and_marked_for_a_split(monkeypatch: pytest.MonkeyPatch) -> None:
    cut = DeliveryPartialError("c0ffee", "budget reached")
    steps, runner, result = _run(monkeypatch, _outcome(OUTCOME_PARTIAL, draft=True), error=cut)
    tail = [
        "_changed_paths",
        "draft.kept_facts",
        "draft.refresh",
        "emit:pr.opened",
        "draft.stays_open",
        "_release_partial_if_capable",
        "split.mark",
        "_mark_waiting_for_split",
    ]
    assert steps == _order(tail)
    assert runner.events[-1]["event_type"] == "pr.opened"
    assert result["partial"] is True
    assert result["commit"] == "c0ffee"


def test_a_continued_draft_that_passes_clears_its_saved_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    steps: list[str] = []
    _patch_module(monkeypatch, steps, _outcome(OUTCOME_COMPLETE, draft=False), kept=False)
    _attempt(_Runner(steps, None, continued="12"))
    assert steps == _order(["draft.refresh", "emit:pr.opened", "retry.clear"])


class _Collector:
    """A check runner whose collection of the suite ends as given; it notes each command it ran."""

    def __init__(self, returncode: int, stdout: str) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.commands: list[str] = []

    def __call__(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env, timeout
        self.commands.append(command)
        return subprocess.CompletedProcess(command, self.returncode, self.stdout, "")


def _redeliver(monkeypatch: pytest.MonkeyPatch, collector: _Collector, pr: str | None) -> list[str]:
    """One attempt with the real collection step before the push (issue #5528); the steps it took."""
    steps: list[str] = []
    _patch_module(monkeypatch, steps, _outcome(OUTCOME_COMPLETE, draft=False), kept=False)
    monkeypatch.setattr(attempt_module, "collect_first", collect_first)
    runner = _Runner(steps, None, continued=pr)
    runner.check_runner = collector
    _attempt(runner)
    return steps


def test_a_redelivery_does_not_push_while_its_suite_fails_to_collect(monkeypatch: pytest.MonkeyPatch) -> None:
    collector = _Collector(2, LOCAL_COLLECTION)
    broken = re.escape("tests/test_quiet_shown.py: ImportError: cannot import name 'trace'")

    with pytest.raises(DeliveryError, match=broken):
        _redeliver(monkeypatch, collector, "5516")

    assert collector.commands == [collect_first.COLLECT_COMMAND]
    assert "pytest --collect-only" in collector.commands[0]


def test_a_redelivery_whose_suite_collects_pushes(monkeypatch: pytest.MonkeyPatch) -> None:
    collector = _Collector(0, "2 tests collected\n")

    steps = _redeliver(monkeypatch, collector, "5516")

    assert collector.commands == [collect_first.COLLECT_COMMAND]
    assert "_push" in steps


def test_a_first_delivery_and_an_unnamed_failure_never_stop_the_push(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _Collector(2, LOCAL_COLLECTION)
    assert "_push" in _redeliver(monkeypatch, first, None)
    assert first.commands == []

    no_tool = _Collector(2, "error: Failed to spawn: `pytest`\n")
    assert "_push" in _redeliver(monkeypatch, no_tool, "5516")
