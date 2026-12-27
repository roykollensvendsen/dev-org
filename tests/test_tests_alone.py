"""The script that runs each test file alone names the one that needs another (issue #4923)."""

import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import tests_alone

#: Sets a value in the process that the second file reads.
SETS_STATE = "import os\n\nos.environ['TESTS_ALONE_SHARED'] = '1'\n\n\ndef test_sets():\n    assert True\n"
#: Passes only when the first file ran earlier in the same process.
NEEDS_STATE = (
    "import os\n\n\ndef test_needs():\n"
    "    assert os.environ.get('TESTS_ALONE_SHARED') == '1', 'needs test_a_sets first'\n"
)


def write_pair(root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """Two throwaway test files: one passes alone, one needs the other's state."""
    folder = root / "tests"
    folder.mkdir()
    sets = folder / "test_a_sets.py"
    needs = folder / "test_b_needs.py"
    sets.write_text(SETS_STATE)
    needs.write_text(NEEDS_STATE)
    return sets, needs


def test_only_the_file_that_needs_another_is_listed(tmp_path, capsys, monkeypatch):
    """Together both pass; alone, only the file needing state is listed."""
    monkeypatch.delenv("TESTS_ALONE_SHARED", raising=False)
    # The script hands its file to pytest this way; when this file runs under
    # the script, the run of the pair below must not inherit it.
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    write_pair(tmp_path)
    together = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:randomly", "-p", "no:cacheprovider", "tests"],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )
    assert together.returncode == 0, "the pair passes in one process"
    code = tests_alone.main(["--root", str(tmp_path)])
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        "tests/test_b_needs.py: AssertionError: needs test_a_sets first",
        "1 of 2 files fail alone",
    ]
    assert code == 1


def test_files_runs_only_the_given_files_and_exits_by_result(tmp_path, capsys, monkeypatch):
    """With --files only those files run: exit 0 when none fails, 1 when one does."""
    monkeypatch.delenv("TESTS_ALONE_SHARED", raising=False)
    sets, needs = write_pair(tmp_path)
    assert tests_alone.main(["--root", str(tmp_path), "--files", str(sets)]) == 0
    assert capsys.readouterr().out.splitlines() == ["0 of 1 files fail alone"]
    assert tests_alone.main(["--root", str(tmp_path), "--files", str(needs), "--jobs", "2"]) == 1
    assert capsys.readouterr().out.splitlines()[-1] == "1 of 1 files fail alone"


def test_first_error_line_falls_back_to_the_last_line():
    """Without an E line, the last line pytest printed is the error shown."""
    assert tests_alone.first_error_line("E   boom\nE   later\n") == "boom"
    assert tests_alone.first_error_line("collecting\nERROR: no such file\n") == "ERROR: no such file"
    assert tests_alone.first_error_line("") == "no output"
