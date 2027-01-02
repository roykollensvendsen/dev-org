"""``dev-org doctor`` prints the accepted isolation risk on every call (DEL-R31, DEL-R32).

dev-org must never claim more isolation than it has: as long as no
container exists, every ``doctor`` call shows the ``isolation`` row as a
``note`` with the words of DEL-E2. The note is never ``ok``, never one of
the required checks, and never moves the exit code. Each test runs the
real ``doctor`` command on the rows the doctor story holds, so nothing
reads the operator's own folders (DEL-R38).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import doctor
from dev_org.entries.commands.doctor.checks import CHECK_NAMES, ISOLATION_NOTE, NOT_REQUIRED, Row
from dev_org.entries.commands.status.tests import test_cli_show as story

if TYPE_CHECKING:
    import pytest

#: The isolation row's two lines as DEL-E2 prints them.
NOTE_LINES = [
    "  isolation   note  the engine runs as your user, with no container.",
    "                    This is an accepted risk for this generation.",
]

#: The same two lines when a ``MISSING`` row widens the state column by two.
WIDE_NOTE_LINES = [
    "  isolation   note     the engine runs as your user, with no container.",
    "                       This is an accepted risk for this generation.",
]

#: A required check that is missing: the model refuses for want of credit.
MODEL_MISSING = Row(
    name="model",
    state="MISSING",
    found="deepseek-v4-flash refuses: no credit left",
    fix="add credit at the provider, then:",
    command="dev-org start",
)


def _doctor(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], **overrides: Row
) -> tuple[int, list[str]]:
    """Run ``dev-org doctor`` on the story's rows, with the named rows replaced; its code and lines."""
    story.hold_story(monkeypatch)
    monkeypatch.setattr(doctor, "_rows", lambda: story._rows(**overrides))
    code = cli.main(["doctor"])
    return code, capsys.readouterr().out.splitlines()


def _isolation_block(lines: list[str]) -> list[str]:
    """The isolation row's own line and the one its second sentence wraps to."""
    start = [line.startswith("  isolation ") for line in lines].index(True)
    return lines[start : start + 2]


def test_doctor_prints_the_isolation_note_on_every_call(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, lines = _doctor(monkeypatch, capsys)
    assert code == 0
    assert _isolation_block(lines) == NOTE_LINES
    code, lines = _doctor(monkeypatch, capsys, model=MODEL_MISSING)
    assert code == 1
    assert lines[0] == "1 of 15 missing: model, 1 note"
    assert _isolation_block(lines) == WIDE_NOTE_LINES


def test_the_isolation_note_is_never_ok_and_never_required(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ISOLATION_NOTE[:2] == ("isolation", "note")
    # The required checks are the DEL-E2 checks less the optional ones; the note is neither.
    assert "isolation" not in CHECK_NAMES
    assert "isolation" not in NOT_REQUIRED
    code, lines = _doctor(monkeypatch, capsys)
    assert code == 0
    assert lines[0] == f"all {len(CHECK_NAMES)} in place, 1 note"
    assert not any(line.startswith("  isolation   ok") for line in lines)
    assert sum(line.startswith("  isolation ") for line in lines) == 1
