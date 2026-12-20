"""The checks of ``doctor`` are kept apart from its report (issue #1793).

Every check returns a plain row, or None for a note with nothing to say,
and prints nothing; the report renders the rows it is given.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org import checkout_staleness, service
from dev_org.commands.doctor import checks, report
from dev_org.core import tmux as tmux_sessions

#: The checks the doctor package makes itself, by the name it gives each.
OWN_CHECKS = (
    "_check_program",
    "_check_folders",
    "_check_scratch_disk",
    "_check_github",
    "_check_main",
    "_check_clone",
    "_check_engine",
    "_check_log",
    "_check_tmux",
    "_check_loop",
    "_check_leftovers",
    "_kept_note",
    "_leftover_process_note",
)


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No tool is installed and no probe runs, so no check reaches the machine or the network."""
    monkeypatch.setattr(checks.shutil, "which", lambda _name: None)
    monkeypatch.setattr(checks, "_run", lambda *_a, **_k: None)
    monkeypatch.setattr(checkout_staleness, "checkout_staleness", lambda: None)
    monkeypatch.setattr(service, "_durable_store", lambda **_k: None)
    monkeypatch.setattr(tmux_sessions, "tmux_available", lambda: False)


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize("name", OWN_CHECKS)
def test_every_check_returns_a_result_without_printing(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    result = getattr(checks, name)()
    assert result is None or isinstance(result, checks.Row)
    if result is not None:
        assert result.name
        assert result.state in {"ok", "note", "MISSING"}
    assert capsys.readouterr() == ("", "")


def test_the_report_renders_rows_it_is_given_without_checking_anything() -> None:
    rows = [checks.Row(name=name, state="ok", found="fine") for name in checks.CHECK_NAMES]
    rows[8] = checks.Row("model", "MISSING", "no model", fix="name one")
    kept = checks.Row("kept", "note", "one folder")
    lines = report.render(rows, [kept], datetime(2026, 12, 19, tzinfo=UTC))
    assert lines[0] == "1 of 14 missing: model, 2 notes"
    assert lines[1].startswith(f"{checks.REPO}, checked ")
    names = [line.split()[0] for line in lines[3:] if line.startswith("  ") and not line.startswith("   ")]
    assert names[-3:] == ["isolation", "kept", "model"]
