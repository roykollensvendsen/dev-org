"""The attempt run lives in its own file and the runner inherits it (issue #2281)."""

from __future__ import annotations

import pathlib

from dev_org.core import delivery
from dev_org.core.delivery import DeliveryRunner
from dev_org.core.delivery.attempt_run import AttemptRun, AttemptRunMixin
from dev_org.state.models import Attempt, Task

LIMIT = 800


def test_the_runner_runs_its_attempt_from_the_attempt_run_file() -> None:
    """AC1: ``_run_attempt`` is defined in ``attempt_run.py``, not in the runner."""
    assert issubclass(DeliveryRunner, AttemptRunMixin)
    assert "_run_attempt" not in vars(DeliveryRunner)
    assert "_run_attempt" in vars(AttemptRunMixin)
    assert "_release_partial_if_capable" in vars(AttemptRunMixin)


def test_an_attempt_run_names_its_ids_in_the_draft_helpers_order() -> None:
    """AC1: the facts one attempt carries give the task, attempt and issue ids."""
    task = Task(id="t-GH-1", organization_id="o", project_id="p", external_id="GH-1", title="t")
    run = AttemptRun("GH-1", "t", {}, task, Attempt(id="a-1", task_id=task.id), "devorg-t-GH-1-x")
    assert run.ids() == ("t-GH-1", "a-1", "GH-1")


def test_the_runner_file_is_under_the_size_limit() -> None:
    """AC3: after the move the runner's file is under 800 lines (ADR-DEV-036)."""
    source = pathlib.Path(delivery.__file__)
    assert len(source.read_text(encoding="utf-8").splitlines()) < LIMIT
