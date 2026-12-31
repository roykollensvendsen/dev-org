"""A lint failure goes back to the engine before the full local checks (issue #6329).

PR #6326 left a PLC0207 finding its engine never saw; the full checks named it
after seven minutes, too late for a hand-back, and the draft was pushed red.
Each test here drives one whole delivery through the real runner with a
scripted engine and a check runner that both write to one list of what happened.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery import DeliveryRunner, lint_first
from dev_org.core.delivery.tests.test_delivery import FakeBoard, FakeGateway, FakeGit, _git, _git_out

if TYPE_CHECKING:
    from collections.abc import Mapping

_FILE = "src/dev_org/core/quality/trial.py"
_FINDING = f"{_FILE}:117:12: PLC0207 [*] Accessing only the first or last element of `str.split()`"
_LINT = "uv run ruff check --output-format concise --quiet . && uv run ruff format --check ."
_FULL = "uv run --all-extras dev-org check"


class _Engine:
    """Writes the trial file with the finding on its first turn, and fixes it on a later one."""

    def __init__(self, happened: list[str]) -> None:
        self.happened = happened
        self.prompts: list[str] = []

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Note the turn and commit the trial file: with the finding first, fixed after."""
        del task, attempt, budget
        self.prompts.append(mandate)
        self.happened.append("engine")
        where = pathlib.Path(workspace)
        path = where / _FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        fixed = len(self.prompts) > 1
        path.write_text("value = text.partition(':')[0]\n" if fixed else "value = text.split(':')[0]\n")
        _git(where, "add", _FILE)
        _git(where, "commit", "-m", "fix: Read the trial's first field" if fixed else "feat: Add the trial")
        return _git_out(where, "rev-parse", "HEAD").strip()


class _Checks:
    """The lint gate fails while the file holds the finding; the full check passes its tests."""

    def __init__(self, happened: list[str]) -> None:
        self.happened = happened

    def __call__(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        """Lint reads the file; the full check reports its tests as passed."""
        del env, timeout
        if command.startswith("uv run ruff"):
            self.happened.append(f"lint {command}")
            found = ".split(" in (cwd / _FILE).read_text()
            out = f"{_FINDING}\nFound 1 error.\n[*] 1 fixable with the `--fix` option.\n" if found else ""
            return subprocess.CompletedProcess(command, int(found), out, "")
        self.happened.append("full")
        return subprocess.CompletedProcess(command, 0, "299 passed in 380s\n", "")


def _workspace(folder: pathlib.Path) -> pathlib.Path:
    (folder / "docs").mkdir(parents=True)
    (folder / "docs" / "README.md").write_text("Docs root.\n")
    _git(folder, "init", "-b", "main")
    _git(folder, "config", "user.email", "test@dev-org.local")
    _git(folder, "config", "user.name", "dev-org test")
    _git(folder, "add", ".")
    _git(folder, "commit", "-m", "init")
    return folder


def _deliver(tmp_path: pathlib.Path, *, budget_s: int = 3600) -> tuple[list[str], _Engine, dict[str, object]]:
    happened: list[str] = []
    engine = _Engine(happened)
    runner = DeliveryRunner(
        workspace=_workspace(tmp_path / "repo"),
        gateway=FakeGateway(board=FakeBoard(title="Measure the trial"), git=FakeGit()),
        engine=engine,  # type: ignore[arg-type]
        engine_budget_s=budget_s,
        verify_commands=(_FULL,),
        scratch_root=tmp_path / "scratch",
    )
    runner.check_runner = _Checks(happened)
    runner.lint_commands = (_LINT,)
    result = runner.deliver(external_id="GH-6315")
    return happened, engine, result


def test_a_plc0207_finding_like_pr_6326_goes_back_before_the_full_check(tmp_path: pathlib.Path) -> None:
    """AC1, AC2: the engine gets the finding before the full check, which runs once, after the fix."""
    happened, engine, result = _deliver(tmp_path)

    assert len(engine.prompts) == 2
    assert _FINDING in engine.prompts[1]  # the gate's whole output, not its first line only
    assert "Found 1 error." in engine.prompts[1]
    turns = [index for index, seen in enumerate(happened) if seen == "engine"]
    assert happened.count("full") == 1
    assert turns[1] < happened.index("full")
    lints = [index for index, seen in enumerate(happened) if seen.startswith("lint")]
    assert lints[0] < turns[1] < lints[-1] < happened.index("full")  # linted again after the fix
    assert _FILE in happened[lints[0]]  # on the changed files, not the whole tree
    assert " . " not in happened[lints[0]]
    assert result.get("failed_check") is None


def test_no_turn_is_given_when_the_full_checks_would_not_fit_after_it(tmp_path: pathlib.Path) -> None:
    """With too little time left for a turn plus the full checks, the full checks decide alone."""
    happened, engine, _result = _deliver(tmp_path, budget_s=60)

    assert len(engine.prompts) == 1
    assert happened.count("full") == 1


def test_the_gate_runs_on_changed_python_files_that_still_exist(tmp_path: pathlib.Path) -> None:
    (tmp_path / "a.py").write_text("")
    files = lint_first.linted_files(["a.py", "gone.py", "docs/x.md"], tmp_path)
    assert files == ("a.py",)
    assert lint_first.on_files(_LINT, files) == _LINT.replace(" .", " a.py")
