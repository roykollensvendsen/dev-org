"""The loop checks the hub before every attempt, with doctor's own words (issue #697)."""

from __future__ import annotations

import argparse

import pytest

from dev_org import service
from dev_org.commands import doctor, start, work
from dev_org.core import hub_checks
from dev_org.core.delivery import DeliveryRefusedError

KEY_GONE = "openai/gpt-5: ENGY_API_KEY is missing from keys.env"


def _all_ok(monkeypatch: pytest.MonkeyPatch, **missing: doctor.Row) -> None:
    """Every check in place but those named, which are missing."""
    for name in hub_checks.CHECK_NAMES:
        row = missing.get(name, doctor.Row(name, "ok", "ok"))
        monkeypatch.setattr(doctor, f"_check_{name}", lambda row=row: row)


def _missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _all_ok(
        monkeypatch,
        model=doctor.Row("model", "MISSING", KEY_GONE, fix="add ENGY_API_KEY=<sk-engy-...> to it"),
    )


def test_missing_key_refused_by_doctor_and_loop_in_same_words(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _missing_key(monkeypatch)
    monkeypatch.setattr(doctor, "generation_report", lambda: ([], 0))
    monkeypatch.setattr(doctor, "_loop_running", lambda: True)
    for note in ("_check_scratch_disk", "_kept_note", "_leftover_process_note"):
        monkeypatch.setattr(doctor, note, lambda: None)
    assert doctor.doctor(argparse.Namespace()) == 1
    doctor_out = capsys.readouterr().out

    events: list[tuple[str, dict[str, object]]] = []
    started: list[object] = []
    deliver = hub_checks.guard(
        started.append, doctor.hub_missing, lambda kind, data: events.append((kind, data))
    )
    issue = argparse.Namespace(external_id="697")
    with pytest.raises(DeliveryRefusedError):
        deliver(issue)

    assert started == []  # no engine session started
    assert events[0][0] == "delivery.refused"
    payload = events[0][1]
    assert payload["reason"] == f"model: {KEY_GONE}"
    assert payload["external_id"] == "GH-697"
    assert KEY_GONE in doctor_out
    assert "add ENGY_API_KEY=<sk-engy-...> to it" in str(payload["detail"])


def test_attempt_runs_when_hub_is_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    _all_ok(monkeypatch)
    started: list[object] = []
    deliver = hub_checks.guard(started.append, doctor.hub_missing, lambda _kind, _data: None)
    deliver("issue")
    assert started == ["issue"]


def test_not_required_checks_never_refuse(monkeypatch: pytest.MonkeyPatch) -> None:
    _all_ok(monkeypatch, tmux=doctor.Row("tmux", "MISSING", "no tmux"))
    assert doctor.hub_missing() == []


def test_start_with_failed_hub_check_starts_no_loop(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _missing_key(monkeypatch)
    monkeypatch.setattr(work, "_disk_has_room", lambda: True)
    args = argparse.Namespace(dry_run=False, repo="o/r", loop=True)
    monkeypatch.setattr(service, "_ensure_loop_labels", lambda _repo: None)
    built: list[object] = []
    monkeypatch.setattr(service, "BoardLoop", lambda **kw: built.append(kw))
    assert work.work(args) == 1
    out = capsys.readouterr().out
    assert built == []
    assert "the hub lacks what a delivery needs: model" in out
    assert KEY_GONE in out
    assert "fix: add ENGY_API_KEY=<sk-engy-...> to it" in out


def test_dev_org_start_with_failed_hub_check_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _missing_key(monkeypatch)
    started: list[object] = []
    monkeypatch.setattr(service, "start_loop", started.append)
    assert start.start(argparse.Namespace(once=False)) == 1
    out = capsys.readouterr().out
    assert started == []  # no loop was started
    assert "the hub lacks what a delivery needs: model" in out
    assert "fix: add ENGY_API_KEY=<sk-engy-...> to it" in out
