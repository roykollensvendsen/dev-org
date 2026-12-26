"""The session report of writes to the operator's folders (DEL-R38).

DEL-R38 isolates tests from the operator's live state by path, and names a
mount sandbox as the next step only if a further leak is measured. Nothing
measured leaks until now; ``live_state_writes`` is that measure, and these
tests pin it: a seeded write into a fake operator folder is named in the
report with the test that was running, and a clean run reports none. The
proof uses a stand-in path, so it never touches the real operator's folders.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import live_state_writes
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture(autouse=True)
def _the_proof_does_not_leak_into_the_suite_s_report() -> Iterator[None]:
    """Reset the recorder after each proof, so a real suite's report stays clean.

    These tests drive ``record`` directly with stand-in paths. A clean suite
    records nothing (every operator-folder write is refused and fails its
    test), so clearing here leaves the session report honestly at ``none``.
    """
    yield
    live_state_writes.begin_session()


def test_a_clean_run_reports_none(tmp_path: Path) -> None:
    """A session with no write to the operator's folders says none were made."""
    live_state_writes.begin_session()
    name = live_state_writes.report_file(tmp_path).name
    report = live_state_writes.render()
    assert name == live_state_writes.REPORT_FILENAME
    assert "No file was created or changed" in report
    assert "These files were created or changed" not in report


def test_a_seeded_write_is_named_with_the_test_that_ran(tmp_path: Path) -> None:
    """A write into a fake operator folder is named, with the running test."""
    live_state_writes.begin_session()
    operator_state = tmp_path / "operator-state"
    marker = operator_state / "loop-stop"
    live_state_writes.set_current_test("test_live_state_writes.py::test_a_seeded_write")
    live_state_writes.record("open", str(marker))

    report = live_state_writes.render()

    assert "These files were created or changed" in report
    assert str(marker) in report
    assert "test_a_seeded_write" in report


def test_a_write_outside_any_test_says_so(tmp_path: Path) -> None:
    """A write the audit hook sees between tests is named, not lost."""
    live_state_writes.begin_session()
    live_state_writes.set_current_test(None)
    live_state_writes.record("os.remove", str(tmp_path / "config" / "follow.jsonl"))

    report = live_state_writes.render()

    assert "follow.jsonl" in report
    assert "outside any test" in report
