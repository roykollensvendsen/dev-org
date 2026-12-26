"""The repository-readiness slice (t-GH-4593): plain ``dev-org init`` maps a repo.

Section 4 of the specification promises that ``dev-org init`` maps a project's
repository before dev-org starts on it. This slice builds the look only: the
command names each of the pieces a project needs as found or missing, says how
to add each missing one, and exits 0 only when nothing is missing. The command
writes nothing and leaves the ``--hub`` form as it was.
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib

    import pytest

from dev_org import cli
from dev_org.state import forms

NAMES = ("licence", "specification", "CI workflow", "issue form", "check commands")


def _complete_repo(repo: pathlib.Path) -> None:
    """Fill a folder with the pieces a project needs, as dev-org's own has them."""
    repo.mkdir(parents=True)
    (repo / "LICENSE").write_text("the licence text\n", encoding="utf-8")
    (repo / "spec").mkdir()
    (repo / "spec" / "README.md").write_text("# The project\n", encoding="utf-8")
    (repo / ".github").mkdir()
    (repo / ".github" / "workflows").mkdir()
    (repo / ".github" / "workflows" / "checks.yml").write_text("on: push\n", encoding="utf-8")
    (repo / ".github" / "ISSUE_TEMPLATE").mkdir()
    (repo / ".github" / "ISSUE_TEMPLATE" / "slice.md").write_text("Short name:\n", encoding="utf-8")


def _settings_file() -> pathlib.Path:
    """The project settings file of this test's own config folder."""
    return forms.config_dir() / "config.toml"


def _write_check_commands() -> None:
    """Name the project's check commands in this test's own settings file."""
    _settings_file().write_text(
        "[project]\n"
        'repository = "example/shop"\n'
        '[checks."example/shop"]\n'
        'commands = ["uv run pytest"]\n',
        encoding="utf-8",
    )


def _run(
    repo: pathlib.Path,
    *,
    with_check_commands: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, list[str]]:
    """Run plain ``dev-org init`` inside ``repo``; return its code and stdout lines.

    The settings file is left as the suite's fixture set it up, except that
    ``with_check_commands`` fills it, so the empty case reads no check commands.
    """
    settings_file = _settings_file()
    if with_check_commands:
        _write_check_commands()
    else:
        settings_file.unlink(missing_ok=True)
    monkeypatch.chdir(repo)
    code = cli.main(["init"])
    out, _err = capsys.readouterr()
    return code, out.splitlines()


def _report_of(lines: list[str]) -> dict[str, bool]:
    """The found/missing verdict for each named piece, from the printed lines."""
    out: dict[str, bool] = {}
    for line in lines:
        name, _, verdict = line.partition(":")
        if name in NAMES:
            out[name] = verdict.strip().startswith("found")
    return out


def test_init_names_what_is_found_and_missing(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: plain init names each piece as found or missing, on complete and empty repos."""
    complete = tmp_path / "complete"
    _complete_repo(complete)

    code, lines = _run(complete, with_check_commands=True, monkeypatch=monkeypatch, capsys=capsys)

    assert code == 0
    report = _report_of(lines)
    assert report == dict.fromkeys(NAMES, True)

    empty = tmp_path / "empty"
    empty.mkdir()
    code, lines = _run(empty, with_check_commands=False, monkeypatch=monkeypatch, capsys=capsys)
    assert code == 1
    report = _report_of(lines)
    assert report == dict.fromkeys(NAMES, False)


def test_init_says_the_next_step_for_each_missing_piece(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: every missing piece gets one plain sentence, and the exit code follows."""
    empty = tmp_path / "empty"
    empty.mkdir()

    code, lines = _run(empty, with_check_commands=False, monkeypatch=monkeypatch, capsys=capsys)

    assert code == 1
    by_name = {line.split(":", 1)[0]: line for line in lines if line.split(":", 1)[0] in NAMES}
    assert set(by_name) == set(NAMES)
    for name in NAMES:
        sentence = by_name[name].split("—", 1)[1].strip() if "—" in by_name[name] else ""
        assert sentence, f"{name} should carry one next-step sentence"
        assert sentence.endswith("."), f"{name}'s next step must end the sentence: {sentence!r}"
        assert "\n" not in sentence, f"{name}'s next step must be one sentence: {sentence!r}"

    complete = tmp_path / "complete"
    _complete_repo(complete)
    code, lines = _run(complete, with_check_commands=True, monkeypatch=monkeypatch, capsys=capsys)
    assert code == 0
    assert all("missing" not in line for line in lines if line.split(":", 1)[0] in NAMES)


def test_init_changes_nothing_and_keeps_the_hub_form(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: the look writes nothing, gives the same answer twice, and keeps --hub as is."""
    repo = tmp_path / "repo"
    _complete_repo(repo)
    before = sorted(path.name for path in repo.rglob("*"))

    code, first = _run(repo, with_check_commands=True, monkeypatch=monkeypatch, capsys=capsys)
    assert code == 0
    code, second = _run(repo, with_check_commands=True, monkeypatch=monkeypatch, capsys=capsys)
    assert code == 0
    assert first == second

    after = sorted(path.name for path in repo.rglob("*"))
    assert after == before, "plain init must not write into the repository"

    # The --hub form still sets one project hub up, unchanged.
    hub = tmp_path / "hub"
    code = cli.main(["init", "--hub", str(hub), "--project", "example/shop"])
    _out, _err = capsys.readouterr()
    assert code == 0
    config = hub / "config" / "config.toml"
    assert config.exists()
    with config.open("rb") as handle:
        assert tomllib.load(handle)["project"]["repository"] == "example/shop"
