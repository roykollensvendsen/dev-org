"""A module agent changes only its module's folder (issue #1029, ADR-DEV-036).

An issue labelled ``module:<name>`` is delivered with ``src/dev_org/<name>/``
as its only writable place. The engine's brief names the folder and its
agent file, and a delivery that changed a file outside it is refused before
a pull request opens, naming the files. These tests cover the pure decision
and a delivery attempt on a real git working copy, one that stays inside the
folder and one that strays.
"""

from __future__ import annotations

import re
import subprocess
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.workspace.workspace import rebase
from dev_org.core.plan.modules.module_scope import (
    ModuleScope,
    ModuleScopeError,
    module_brief,
    refuse_strays,
    scope_of,
)
from dev_org.foundation.state.models import Attempt, Task

if TYPE_CHECKING:
    import pathlib

TUI_ISSUE: dict[str, object] = {"title": "t", "body": "Change the view.", "labels": ["module:tui", "ready"]}

# -- the pure decision ----------------------------------------------------------


def test_an_issue_with_one_module_label_is_scoped_to_that_folder() -> None:
    scope = scope_of(TUI_ISSUE)
    assert scope == ModuleScope(name="tui")
    assert scope is not None
    assert scope.folder == "src/dev_org/entries/tui/"
    assert scope.agent_file == "src/dev_org/entries/tui/AGENTS.md"


def test_labels_given_as_objects_are_read_too() -> None:
    assert scope_of({"labels": [{"name": "module:tui"}]}) == ModuleScope(name="tui")


def test_an_issue_without_a_module_label_keeps_the_whole_repository() -> None:
    issue: dict[str, object] = {"labels": ["ready"]}
    assert scope_of(issue) is None
    assert module_brief(issue) == ""
    refuse_strays(issue, ["anything/anywhere.py"])


def test_an_issue_on_two_modules_is_a_managers_issue_and_not_scoped() -> None:
    issue: dict[str, object] = {"labels": ["module:tui", "module:voice"]}
    assert scope_of(issue) is None
    refuse_strays(issue, ["src/dev_org/core/delivery.py"])


def test_the_brief_names_the_folder_and_its_agent_file() -> None:
    brief = module_brief(TUI_ISSUE)
    assert "`src/dev_org/entries/tui/`" in brief
    assert "`src/dev_org/entries/tui/AGENTS.md`" in brief
    assert "refused" in brief


def test_a_delivery_inside_the_folder_passes() -> None:
    refuse_strays(TUI_ISSUE, ["src/dev_org/entries/tui/app.py", "src/dev_org/entries/tui/tests/test_app.py"])


def test_a_delivery_that_strays_is_refused_naming_every_stray_file() -> None:
    paths = ["src/dev_org/entries/tui/app.py", "src/dev_org/core/delivery.py", "tests/test_x.py"]
    with pytest.raises(ModuleScopeError) as raised:
        refuse_strays(TUI_ISSUE, paths)
    message = str(raised.value)
    assert "src/dev_org/core/delivery.py" in message
    assert "tests/test_x.py" in message
    assert "src/dev_org/entries/tui/app.py" not in message


def test_a_folder_with_the_same_prefix_is_still_outside() -> None:
    with pytest.raises(ModuleScopeError, match=re.escape("src/dev_org/entries/tuiextra/x.py")):
        refuse_strays(TUI_ISSUE, ["src/dev_org/entries/tuiextra/x.py"])


# -- a delivery attempt on a real working copy ----------------------------------


class _ReachedError(Exception):
    """Raised by the step after the guard, to prove the guard let it pass."""


class _Engine:
    """An engine double that commits one file and records its brief."""

    def __init__(self, workspace: pathlib.Path, path: str) -> None:
        self.workspace = workspace
        self.path = path
        self.mandate = ""

    def deliver_issue(
        self, *, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str
    ) -> str:
        del task, attempt, budget, workspace
        self.mandate = mandate
        target = self.workspace / self.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("changed = True\n")
        _git(self.workspace, "add", self.path)
        _git(self.workspace, "commit", "-m", "feat: Change the view")
        return _git(self.workspace, "rev-parse", "HEAD").strip()


class _Gateway:
    """A gateway double that fails the test if a pull request would open."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        del external_id
        return dict(TUI_ISSUE)

    def open_pr(self, **kwargs: object) -> str:
        del kwargs
        pytest.fail("a pull request opened for a delivery the guard must refuse")


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _attempt_that_changes(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> tuple[Any, _Engine]:
    """Run one delivery attempt whose engine commits ``path`` on its branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "README.md").write_text("Base.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    branch = "devorg-t-GH-1029-scope"
    _git(tmp_path, "checkout", "-b", branch)

    engine = _Engine(tmp_path, path)
    runner = DeliveryRunner(
        workspace=tmp_path, gateway=_Gateway(), engine=cast("Any", engine), engine_budget_s=30
    )
    # Only the engine's brief and the guard after it are under test here: the
    # time bookkeeping and the rebase need a hub and a remote this copy lacks,
    # and the step after the guard raises to show the guard let it through.
    monkeypatch.setattr(runner, "_engine_work_budget_s", lambda: 30)
    monkeypatch.setattr(runner, "_record_checks_time_reserve", lambda **_: None)
    monkeypatch.setattr(runner, "_record_session_usage", lambda **_: None)
    monkeypatch.setattr(runner, "_read_engine_report", lambda: None)
    monkeypatch.setattr(rebase, "rebase_onto_main", lambda *_, **__: None)

    def reached(_branch: str) -> None:
        raise _ReachedError

    monkeypatch.setattr(runner, "_retrail", reached)
    task = Task(id="t-GH-1029", organization_id="o", project_id="p", external_id="GH-1029", title="t")
    attempt = Attempt(id="a-1", task_id=task.id)

    def run() -> object:
        return runner._run_attempt(  # noqa: SLF001 - the test drives one attempt through the guard
            external_id="GH-1029", title="t", issue=dict(TUI_ISSUE), task=task, attempt=attempt, branch=branch
        )

    return run, engine


def test_a_delivery_inside_the_module_folder_goes_on_to_open(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, engine = _attempt_that_changes(tmp_path, monkeypatch, "src/dev_org/entries/tui/app.py")
    with pytest.raises(_ReachedError):
        run()
    assert "src/dev_org/entries/tui/AGENTS.md" in engine.mandate
    assert "`src/dev_org/entries/tui/`" in engine.mandate


def test_a_delivery_that_strays_is_refused_before_a_pull_request_opens(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, engine = _attempt_that_changes(tmp_path, monkeypatch, "src/dev_org/core/delivery.py")
    with pytest.raises(DeliveryError, match=re.escape("src/dev_org/core/delivery.py")):
        run()
    assert "src/dev_org/entries/tui/AGENTS.md" in engine.mandate
