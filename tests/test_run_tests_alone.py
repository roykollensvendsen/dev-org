"""Tests for scripts/run_tests_alone.py: each changed test file passes on its own (issue #5091)."""

from __future__ import annotations

import pathlib
import subprocess
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import run_tests_alone

_SETTER = "import shared\n\ndef test_sets():\n    shared.VALUE = 1\n"
_LEANER = "import shared\n\ndef test_reads():\n    assert shared.VALUE == 1\n"
_SELF_SUFFICIENT = "import shared\n\ndef test_reads():\n    shared.VALUE = 1\n    assert shared.VALUE == 1\n"


def _project(root: pathlib.Path) -> None:
    (root / "shared.py").write_text("VALUE = None\n")
    (root / "test_a_setter.py").write_text(_SETTER)
    (root / "test_b_leaner.py").write_text(_LEANER)


def test_a_file_that_leans_on_another_fails_alone_and_passes_once_it_sets_up_itself(
    tmp_path: pathlib.Path,
) -> None:
    _project(tmp_path)
    leaning = run_tests_alone.run_alone("test_b_leaner.py", cwd=tmp_path)
    assert not leaning.passed
    assert "test_b_leaner.py::test_reads" in leaning.line()
    (tmp_path / "test_b_leaner.py").write_text(_SELF_SUFFICIENT)
    fixed = run_tests_alone.run_alone("test_b_leaner.py", cwd=tmp_path)
    assert fixed.passed
    assert fixed.line().startswith("test_b_leaner.py: passed in ")


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True)


def _branch_adding(root: pathlib.Path, name: str, body: str, *, moved: bool = True) -> None:
    """A repository whose branch ``work`` adds one test file over ``main``.

    Its main has the layer folders of ADR-DEV-047 unless ``moved`` is False.
    """
    _git(root, "init", "-q", "-b", "main")
    (root / "tests").mkdir()
    (root / "tests" / "keep.txt").write_text("")
    if moved:
        (root / "src" / "dev_org" / "foundation").mkdir(parents=True)
        (root / "src" / "dev_org" / "foundation" / "__init__.py").write_text("")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "work")
    (root / "tests" / name).write_text(body)
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "work")


_FAILING = 'def test_reads():\n    value = None\n    assert value == 1, "the shared value was never set"\n'


def test_a_file_that_fails_alone_prints_pytests_report_after_its_verdict(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _branch_adding(tmp_path, "test_fails.py", _FAILING)
    monkeypatch.chdir(tmp_path)
    assert run_tests_alone.main(["main"]) == 1
    printed = capsys.readouterr().out
    verdict, _, report = printed.partition("\n")
    assert verdict.startswith("tests/test_fails.py: FAILED (tests/test_fails.py::test_reads)")
    assert "the shared value was never set" in report
    assert "tests/test_fails.py:3: AssertionError" in report


def test_a_file_that_passes_alone_prints_only_its_verdict_line(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _branch_adding(tmp_path, "test_passes.py", "def test_ok():\n    assert True\n")
    monkeypatch.chdir(tmp_path)
    assert run_tests_alone.main(["main"]) == 0
    printed = capsys.readouterr().out
    assert len(printed.splitlines()) == 1
    assert printed.startswith("tests/test_passes.py: passed in ")


def test_changed_test_files_lists_only_the_test_files_changed_since_the_merge_base(
    tmp_path: pathlib.Path,
) -> None:
    def git(*args: str) -> None:
        _git(tmp_path, *args)

    git("init", "-q", "-b", "main")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_old.py").write_text("")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "work")
    (tmp_path / "tests" / "test_new.py").write_text("")
    (tmp_path / "tests" / "helper.py").write_text("")
    git("add", ".")
    git("commit", "-q", "-m", "work")
    assert run_tests_alone.changed_test_files("main", cwd=tmp_path) == ["tests/test_new.py"]


def test_a_branch_from_main_before_the_folder_move_skips_once_saying_why(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The move changes every test file's imports; running each alone outlasts CI's job."""
    _branch_adding(tmp_path, "test_fails.py", _FAILING, moved=False)
    monkeypatch.chdir(tmp_path)
    assert run_tests_alone.main(["main"]) == 0
    assert capsys.readouterr().out == f"run_tests_alone: {run_tests_alone.BEFORE_THE_MOVE}\n"
