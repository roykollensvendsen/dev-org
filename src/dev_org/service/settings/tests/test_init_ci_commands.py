"""The CI workflow ``dev-org init --write`` creates runs the project's own checks (issue #5702).

DEL-R62 asks that the local checks run as the repository's own checks on
GitHub. The created workflow gets one step per check command the settings
name, in their order, and fails with a pointer to the settings when they name
none, so it never shows green without having checked anything.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.plan.repository import repository_fill
from dev_org.service import settings

if TYPE_CHECKING:
    import pathlib

    import pytest

WORKFLOW = ".github/workflows/checks.yml"
HEAD = repository_fill.template_text("ci-workflow.yml").replace(repository_fill.STEPS_MARKER, "")
STEP = re.compile(r'      - name: (".*")\n        run: (".*")\n')


def _write(
    tmp_path: pathlib.Path,
    commands: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> pathlib.Path:
    """Name ``commands`` for repository ``o/r`` in fresh settings, run ``init --write``, return the repo."""
    path = tmp_path / "config.toml"
    path.write_text(f'[project]\nrepository = "o/r"\n\n[checks."o/r"]\ncommands = {json.dumps(commands)}\n')
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", path)
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    monkeypatch.chdir(repo)
    cli.main(["init", "--write"])
    capsys.readouterr()
    return repo


def _steps(text: str) -> list[tuple[str, str]]:
    """The check steps after the template's fixed head, each scalar read back as YAML reads it.

    Every step is written with JSON-quoted scalars, which YAML reads as
    double-quoted scalars, so ``json.loads`` gives the value a runner sees. The
    whole tail must be steps, or a line would have slipped through unquoted.
    """
    assert text.startswith(HEAD)
    tail = text[len(HEAD) :]
    assert STEP.sub("", tail) == ""
    return [(json.loads(name), json.loads(run)) for name, run in STEP.findall(tail)]


def test_workflow_runs_the_named_commands_in_order(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: each named command is its own step, in order, so a failing one fails the job."""
    repo = _write(tmp_path, ["uv run ruff check .", "uv run pytest -q"], monkeypatch, capsys)

    text = (repo / WORKFLOW).read_text(encoding="utf-8")

    assert [run for _name, run in _steps(text)] == ["uv run ruff check .", "uv run pytest -q"]
    assert "continue-on-error" not in text
    assert "|| true" not in text


def test_workflow_without_commands_fails_and_says_where_to_name_them(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: with no command named, the one step prints an error naming the settings and exits 1."""
    repo = _write(tmp_path, [], monkeypatch, capsys)

    steps = _steps((repo / WORKFLOW).read_text(encoding="utf-8"))

    assert len(steps) == 1
    run = steps[0][1]
    assert run.startswith("echo '::error::")
    assert run.endswith("&& exit 1")
    assert 'dev-org settings, as commands under [checks."owner/repo"]' in run


def test_commands_with_quotes_colon_and_hash_reach_the_runner_unchanged(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: quotes, a colon and a ``#`` survive as one quoted scalar each."""
    commands = ['echo "key: value" # not a comment', "python -c 'print(\"a\\\\b\")'", "make test: all"]
    repo = _write(tmp_path, commands, monkeypatch, capsys)

    steps = _steps((repo / WORKFLOW).read_text(encoding="utf-8"))

    assert [run for _name, run in steps] == commands


def test_a_workflow_already_there_is_never_overwritten(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: with commands named, an existing checks workflow stays byte for byte."""
    own = b"name: mine\non: push\n"
    target = tmp_path / "repo" / WORKFLOW
    target.parent.mkdir(parents=True)
    target.write_bytes(own)

    _write(tmp_path, ["make test"], monkeypatch, capsys)

    assert target.read_bytes() == own
