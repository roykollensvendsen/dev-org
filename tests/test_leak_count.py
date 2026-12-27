"""The leak count over past CI runs reads saved reports and names unread runs (issue #4987).

DEL-R38 builds a mount sandbox only once a snapshot-only leak is measured.
The saved reports here are written by the session report's own renderer, so
the script is tested against the format a real CI run keeps.
"""

from __future__ import annotations

import json
import pathlib
import sys
from typing import TYPE_CHECKING

import live_state_writes
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import leak_count

if TYPE_CHECKING:
    from pathlib import Path

GIT_CONFIG = "/home/op/.config/dev-org/gitconfig"
LOCK = "/home/op/.local/state/dev-org/loop.lock"


def _save_report(folder: Path, changes: list[tuple[str, str]]) -> None:
    """Write one run's report, as a CI run keeps it, with these snapshot-only changes.

    The recorder is swapped for an empty one meanwhile, so the session's own
    records, which the real report counts, are left as they were.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(live_state_writes, "_RECORDS", [])
        for path, test in changes:
            live_state_writes.record_outside("created", path, test)
        text = live_state_writes.render()
    folder.mkdir(parents=True)
    live_state_writes.report_file(folder).write_text(text + "\n", encoding="utf-8")


def test_three_saved_runs_one_missing_print_counts_and_the_unread_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1", [(GIT_CONFIG, "tests/test_a.py::test_one")])
    (tmp_path / "run-2").mkdir()
    _save_report(
        tmp_path / "run-3",
        [(GIT_CONFIG, "tests/test_b.py::test_two"), (LOCK, "tests/test_c.py::test_three")],
    )

    assert leak_count.main(["--runs", "3", "--saved", str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "snapshot-only leaks: 3 in 2 of 3 runs read",
        f"  2 runs  {GIT_CONFIG}  (tests: tests/test_a.py::test_one, tests/test_b.py::test_two)",
        f"  1 runs  {LOCK}  (tests: tests/test_c.py::test_three)",
        "unread, no leak report: run-2",
        "sandbox: due",
    ]


def test_a_clean_report_counts_as_read_with_no_leak(tmp_path: Path) -> None:
    _save_report(tmp_path / "run-1", [])

    printed = leak_count.render(leak_count.saved_runs(tmp_path, 5))

    assert printed == "snapshot-only leaks: 0 in 1 of 1 runs read\nsandbox: not due"


def test_a_measured_leak_ends_the_count_on_sandbox_due(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1", [])
    _save_report(tmp_path / "run-2", [(LOCK, "tests/test_c.py::test_three")])

    assert leak_count.main(["--saved", str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines()[-1] == "sandbox: due"


def test_clean_runs_end_the_count_on_sandbox_not_due(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1", [])
    _save_report(tmp_path / "run-2", [])

    assert leak_count.main(["--saved", str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines()[-1] == "sandbox: not due"


def test_an_unread_run_with_no_leak_ends_on_unknown_never_not_due(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1", [])
    (tmp_path / "run-2").mkdir()
    (tmp_path / "run-3").mkdir()

    assert leak_count.main(["--saved", str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines()[-1] == "sandbox: unknown (2 runs unread)"


def test_json_carries_the_verdict_in_its_sandbox_field(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "clean" / "run-1", [])
    _save_report(tmp_path / "leaked" / "run-1", [(LOCK, "tests/test_c.py::test_three")])
    (tmp_path / "unread" / "run-1").mkdir(parents=True)
    seen = {}
    for case in ("clean", "leaked", "unread"):
        leak_count.main(["--json", "--saved", str(tmp_path / case)])
        seen[case] = json.loads(capsys.readouterr().out)["sandbox"]

    assert seen == {"clean": "not_due", "leaked": "due", "unread": "unknown"}


def test_only_the_last_runs_are_read(tmp_path: Path) -> None:
    _save_report(tmp_path / "run-1", [(LOCK, "tests/test_c.py::test_three")])
    _save_report(tmp_path / "run-2", [])

    assert [run.name for run in leak_count.saved_runs(tmp_path, 1)] == ["run-2"]


def test_a_run_whose_artifact_cannot_be_fetched_is_unread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Failed:
        returncode = 1

    monkeypatch.setattr(leak_count, "run_gh", lambda *_args, **_kwargs: Failed())

    assert leak_count.download("42", tmp_path / "42") == leak_count.Run("42", None)


def test_a_change_with_started_commands_keeps_the_next_change_and_clean_suspects() -> None:
    text = "\n".join(
        [
            "snapshot only: 2 changes",
            (
                f"  - created  {GIT_CONFIG}  (suspects: tests/test_a.py::test_one)"
                "  (started a non-Python child: tests/test_a.py::test_one (git))"
            ),
            "      started: tests/test_a.py::test_one: git config --global",
            f"  - created  {LOCK}  (suspects: tests/test_c.py::test_three)",
        ]
    )

    assert leak_count.parse_report(text) == [
        (GIT_CONFIG, ["tests/test_a.py::test_one"]),
        (LOCK, ["tests/test_c.py::test_three"]),
    ]
