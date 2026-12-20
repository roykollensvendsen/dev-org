"""The hub checks doctor shows and the loop makes before an attempt (DEL-R33)."""

from __future__ import annotations

import argparse
from dataclasses import replace
from typing import TYPE_CHECKING

from tests.test_delivery_entry import _entry, _RecordingRunner

from dev_org import cli, hub_facts, loop_control
from dev_org.core import hub_checks
from dev_org.sinks import loop_journal

if TYPE_CHECKING:
    import pathlib

    import pytest

_HEALTHY = hub_checks.HubFacts(
    git_installed=True,
    app_id_set=True,
    pem_present=True,
    keys_file="/cfg/keys.env",
    pem_file="/cfg/dev-org-app.pem",
    model="engy/m",
    key_name="ENGY_API_KEY",
    key_reason=None,
    checks_command="make check",
    settings_file="/cfg/config.toml",
)
_NO_KEY = replace(_HEALTHY, key_reason="ENGY_API_KEY is missing from /cfg/keys.env")


def test_a_healthy_hub_lets_the_attempt_run() -> None:
    journal: list[dict[str, object]] = []
    assert hub_facts.refused_attempt("GH-1", journal.append, _HEALTHY) is None
    assert journal == []


def test_a_missing_key_refuses_the_attempt_and_writes_delivery_refused() -> None:
    journal: list[dict[str, object]] = []
    refusal = hub_facts.refused_attempt("GH-7", journal.append, _NO_KEY)
    assert refusal is not None
    assert [record["event_type"] for record in journal] == ["delivery.refused"]
    payload = journal[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["reason"] == "model: engy/m: ENGY_API_KEY is missing from /cfg/keys.env"
    assert journal[0]["task_id"] == "t-GH-7"


def test_doctor_and_the_loop_refuse_one_missing_key_with_the_same_words() -> None:
    journal: list[dict[str, object]] = []
    refusal = hub_facts.refused_attempt("GH-7", journal.append, _NO_KEY)
    row = hub_checks.check_model(_NO_KEY)  # the row doctor shows
    assert row.state == "MISSING"
    assert refusal is not None
    assert refusal.refusal.why == hub_checks.refusal_reason(row)
    payload = journal[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["reason"] == f"{row.name}: {row.found}"


def test_the_attempt_on_a_hub_without_its_key_file_starts_no_engine_session(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real delivery entry refuses before it builds an engine (DEL-R33)."""
    args, captured, _ = _entry(monkeypatch, tmp_path, settings_model="engy/m", runner=_RecordingRunner)
    (tmp_path / "dev-org-app.pem").unlink()
    journal: list[dict[str, object]] = []
    monkeypatch.setattr(loop_journal, "journal_trace_record", journal.append)

    run_delivery = vars(cli)["_run_delivery"]  # the entry the loop runs for every attempt
    assert run_delivery(args, external_id="GH-77") == 1

    assert "engine" not in captured
    assert "start" not in captured
    refused = [record for record in journal if record["event_type"] == "delivery.refused"]
    assert len(refused) == 1
    payload = refused[0]["payload"]
    assert isinstance(payload, dict)
    assert str(payload["reason"]).startswith("identity: the key file is missing: ")


def test_dev_org_start_with_a_missing_check_starts_no_loop_and_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    started: list[str] = []
    monkeypatch.setattr(hub_facts, "read", lambda: replace(_HEALTHY, app_id_set=False))
    monkeypatch.setattr(loop_control, "_set_loop_run_state", started.append)
    monkeypatch.setattr(loop_control, "_loop_run_state", lambda: ("stopped", None))
    assert loop_control.start_loop(argparse.Namespace()) == 1
    assert started == []
    out = capsys.readouterr().out
    assert "identity" in out
    assert "GITHUB_APP_ID is missing from /cfg/keys.env" in out
    assert "give dev-org its id and key" in out
