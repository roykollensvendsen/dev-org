"""The log shows why a delivery was refused and what to do next (LOG-R28, issue #5648).

The person at the terminal reads both when the delivery is refused. These
tests refuse a delivery the way the command and the loop do, and read the
same words back from the log.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.observe.log.log import LogRecord, make_record
from dev_org.core.observe.views.views import log_view
from dev_org.core.observe.views.views.issue_state import issue_state
from dev_org.model.contracts.delivery_error import DeliveryRefusedError
from dev_org.model.machines import hub_checks
from dev_org.service.delivery import delivery_wiring
from dev_org.service.hosts import hub_facts
from dev_org.service.journal.sinks import loop_journal, records
from dev_org.service.journal.sinks.records import log_record_for, log_store
from dev_org.service.loop.loop_events import loop_event_sink

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

READ_AT = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
ERROR = "GH-7 was not delivered: no engine key is set"
WHY = "ENGY_API_KEY is missing from /home/somebody/.config/dev-org/keys.env"
NEXT = "add ENGY_API_KEY=<sk-engy-...> to /home/somebody/.config/dev-org/keys.env, or run dev-org doctor"


@pytest.fixture(autouse=True)
def _own_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test reads and writes a log of its own, with no database beside it."""
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)


def _refusal() -> DeliveryRefusedError:
    return DeliveryRefusedError(error=ERROR, why=WHY, next=NEXT, external_id="GH-7")


def _page(rows: list[LogRecord], *, narrow: bool = False) -> list[str]:
    return log_view.render(
        rows, log_view.LogView(project="example/shop", read_at=READ_AT, issue=7, narrow=narrow)
    )


def _words(lines: list[str]) -> str:
    """The page's words on one line, so a wrapped sentence reads whole."""
    return " ".join(" ".join(lines).split())


def _old_refusal(when: str = "2026-12-02T08:31:00Z") -> LogRecord:
    """A refusal as records were before the cause and the fix were kept."""
    return make_record(
        "delivery.refused",
        "example/shop",
        {"reason": "depends_on_open_issue", "detail": {"issues": [12]}},
        issue=7,
        occurred_at=when,
        text="it depends on #12, which is still open",
    )


def _failed_attempt(when: str) -> LogRecord:
    translated = log_record_for(
        {
            "event_type": "loop.failed",
            "task_id": "t-GH-7",
            "occurred_at": when,
            "payload": {"reason": "engine_died"},
        }
    )
    assert translated is not None
    return translated


def test_the_record_of_a_refusal_carries_its_cause_and_next_step() -> None:
    """Criterion 1: the command's refusal and the loop's are kept with both, beside the old fields."""
    refusal = _refusal()
    loop_journal.journal_loop_failed(refusal)
    loop_event_sink(durable=lambda _record: None)(
        "loop.failed", {"external_id": "7", **refusal.refusal.to_dict()}
    )
    kept = [record.to_dict() for record in log_store().read_all()]
    assert [(row["schema"], row["event_type"], row["issue"]) for row in kept] == [
        ("dev-org.event.v1", "delivery.refused", 7)
    ] * 2
    for row in kept:
        assert row["payload"] == {"reason": "not_set_up", "detail": {"why": WHY, "next": NEXT}}


def test_the_hub_checks_own_refusal_is_kept_with_its_cause_and_next_step() -> None:
    """A hub that lacks its key refuses by another road, and the log says the same."""
    no_key = hub_checks.HubFacts(
        git_installed=True,
        app_id_set=True,
        pem_present=True,
        keys_file="/cfg/keys.env",
        pem_file="/cfg/dev-org-app.pem",
        model="engy/m",
        key_name="ENGY_API_KEY",
        key_reason="ENGY_API_KEY is missing from /cfg/keys.env",
        checks_command="make check",
        settings_file="/cfg/config.toml",
    )
    refused = hub_facts.refused_attempt("GH-7", loop_journal.journal_trace_record, no_key)
    assert refused is not None
    (kept,) = log_store().read_all()
    assert kept.event_type == "delivery.refused"
    assert kept.payload["detail"] == {"why": refused.refusal.why, "next": refused.refusal.next}


def test_a_refusal_that_names_no_issue_gets_no_line() -> None:
    """A board nobody could read refused no delivery, so no issue is said to be refused."""
    loop_journal.journal_loop_failed(DeliveryRefusedError(error="no board", why="offline", next="wait"))
    assert log_store().read_all() == []


def test_the_log_command_prints_the_words_deliver_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: refuse one delivery, then read the log command's own output."""

    def refuse(_args: argparse.Namespace, *, external_id: str) -> int:
        assert external_id == "GH-7"
        raise _refusal()

    monkeypatch.setattr(delivery_wiring, "_run_delivery", refuse)
    monkeypatch.setattr(
        "dev_org.entries.commands.deliver.deliver_guard.guard_deliverable", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        "dev_org.entries.commands.stop.stop_issue.deliver_restart_stopped", lambda *_a, **_k: None
    )
    assert cli.main(["deliver", "7"]) == 1
    printed = capsys.readouterr().out
    assert f"  why:  {WHY}\n  next: {NEXT}\n" in printed

    assert cli.main(["log", "7"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert _words(lines).endswith(f"refused {ERROR} why: {WHY} next: {NEXT}")
    assert [line.split()[0] for line in lines if line.split()[0] in {"why:", "next:"}] == ["why:", "next:"]
    assert max(len(line) for line in lines) <= log_view.STANDARD_WIDTH


def test_the_narrow_page_keeps_both_lines_within_its_width() -> None:
    loop_journal.journal_loop_failed(_refusal())
    lines = _page(log_store().read_all(), narrow=True)
    assert max(len(line) for line in lines) <= log_view.NARROW_WIDTH
    # The long path is broken at the edge there, so only the unbroken words are compared.
    assert "why: ENGY_API_KEY is missing from" in _words(lines)
    assert "or run dev-org doctor" in _words(lines)


def test_an_older_refused_record_prints_as_before() -> None:
    """Criterion 3: no cause and no fix in the record, so no line is added for them."""
    assert _page([_old_refusal()])[3:] == [
        "08:31:00  #7   refused        it depends on #12, which is still open"
    ]


def test_a_later_failure_is_not_hidden_by_an_older_refusal() -> None:
    """The issue waits after a refusal, and has failed once a later attempt fails."""
    refused = _old_refusal("2026-12-02T08:00:00Z")
    failed = _failed_attempt("2026-12-02T09:00:00+00:00")
    assert issue_state([refused], read_at=READ_AT) == "waiting"
    assert issue_state([refused, failed], read_at=READ_AT) == "failed"
    assert issue_state([failed, refused], read_at=READ_AT) == "waiting"
