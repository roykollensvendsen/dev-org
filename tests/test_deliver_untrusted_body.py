"""A body edited by someone else is refused as ``untrusted_text`` (DEL-R39, issue #6562).

DEL-R39 lets an issue's text reach the engine only when the operator set
``ready`` and nobody else edited the body since. ``dev-org deliver`` refuses
such an issue before any engine runs, and the log keeps the refusal with the
reason ``untrusted_text``, the word the log page names for it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring
from dev_org.service.journal.sinks import records
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _own_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test reads and writes a log of its own, with no database beside it."""
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)


def _refused_reason(monkeypatch: pytest.MonkeyPatch, issue: BoardIssue) -> str:
    """Run ``dev-org deliver`` on the one issue and return the logged reason code."""
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [issue])
    assert cli.main(["deliver", issue.external_id]) == 1
    (kept,) = log_store().read_all()
    assert kept.event_type == "delivery.refused"
    return str(kept.payload["reason"])


def _issue(*, ready_by_operator: bool = True, edited_by_other: bool = False) -> BoardIssue:
    return BoardIssue(
        external_id="42",
        title="x",
        labels=frozenset({"ready"}),
        body="## Expected files\n- src/x.py\n",
        ready_by_operator=ready_by_operator,
        edited_by_other=edited_by_other,
    )


def test_a_body_edited_by_someone_else_is_refused_as_untrusted_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: the refusal comes before any engine, logged with ``untrusted_text``."""
    assert _refused_reason(monkeypatch, _issue(edited_by_other=True)) == "untrusted_text"
    assert "edited by someone else" in capsys.readouterr().err


def test_ready_set_by_someone_else_is_refused_with_the_same_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    """The other half of DEL-R39's guard logs the same reason."""
    assert _refused_reason(monkeypatch, _issue(ready_by_operator=False)) == "untrusted_text"
