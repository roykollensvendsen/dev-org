"""A hub runs one project, so a second project in the settings is refused (DEL-R9, issue #6452).

Each test writes a settings file in a temporary config folder and runs the
real ``dev-org start`` or ``dev-org doctor``, so the settings are read as the
operator's would be, and nothing reads the operator's own folders.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import start as start_command
from dev_org.entries.commands.doctor import checks as doctor_checks
from dev_org.entries.commands.status.tests import test_cli_show as story
from dev_org.service import settings
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_ONE = '[project]\nengine = "opencode"\nmodel = "openai/gpt-5"\n'
_TWO = _ONE + '\n[project]\nengine = "opencode"\nmodel = "openai/gpt-5"\n'
_LIST = '[[project]]\nengine = "opencode"\n\n[[project]] # the second\nengine = "codex"\n'

#: The doctor rows that look past the settings, held at ok so only the settings decide.
_HELD_ROWS = (
    "_check_program",
    "_check_folders",
    "_check_github",
    "_check_main",
    "_check_clone",
    "_check_engine",
    "_check_log",
    "_check_tmux",
    "_check_loop",
    "_check_leftovers",
)


def _hub_here(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str) -> None:
    """Keep the settings, keys, key file, run state and stop marker in ``tmp_path``."""
    (tmp_path / "config.toml").write_text(text, encoding="utf-8")
    (tmp_path / "keys.env").write_text("GITHUB_APP_ID=1\n", encoding="utf-8")
    (tmp_path / "dev-org-app.pem").write_text("held\n", encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", tmp_path / "config.toml")
    monkeypatch.setattr(settings, "KEYS_FILE", tmp_path / "keys.env")
    monkeypatch.setattr(settings, "PEM_FILE", tmp_path / "dev-org-app.pem")
    monkeypatch.setattr(loop_control.forms, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(loop_control, "STOP_MARKER", tmp_path / "loop-stop")
    monkeypatch.setattr(start_command.loop_start, "other_generation_runs", lambda _parts: False)
    monkeypatch.setattr(start_command.wiring, "attempt_parts", lambda: None)


def _run(command: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    """Run one command through the parser; its exit code and all it wrote."""
    code = cli.main(command)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_project_entries_counts_both_header_forms(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _hub_here(monkeypatch, tmp_path, _LIST)
    assert settings.project_entries() == 2
    (tmp_path / "config.toml").write_text(_ONE + "[checks]\n", encoding="utf-8")
    assert settings.project_entries() == 1
    (tmp_path / "config.toml").unlink()
    assert settings.project_entries() == 0


def test_two_projects_make_start_exit_1_with_a_why_line_naming_the_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _hub_here(monkeypatch, tmp_path, _TWO)
    code, out = _run(["start"], capsys)
    assert code == 1
    why = [line for line in out.splitlines() if line.strip().startswith("why:")]
    assert len(why) == 1
    assert "[project] is named 2 times" in why[0]
    assert not (tmp_path / "loop-state.json").exists()


def test_two_projects_are_refused_even_with_force(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _hub_here(monkeypatch, tmp_path, _LIST)
    code, out = _run(["start", "--force"], capsys)
    assert code == 1
    assert "[project] is named 2 times" in out


def test_doctor_shows_two_projects_as_one_row_with_its_fix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _hub_here(monkeypatch, tmp_path, _TWO)
    story.hold_story(monkeypatch)
    for name in _HELD_ROWS:
        monkeypatch.setattr(doctor_checks, name, lambda name=name: doctor_checks.Row(name, "ok", "held"))
    monkeypatch.setattr(story.doctor_module, "_rows", doctor_checks.__dict__["_rows"])
    code, out = _run(["doctor"], capsys)
    assert code == 1
    rows = [line for line in out.splitlines() if line.startswith("  project ")]
    assert len(rows) == 1
    assert "MISSING" in rows[0]
    words = " ".join(out.split())
    assert "keep one [project] table there" in words


def test_one_project_starts_as_before(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _hub_here(monkeypatch, tmp_path, _ONE)
    code, out = _run(["start"], capsys)
    assert code == 0
    assert out.splitlines()[-1] == "dev-org start: the loop is running"
