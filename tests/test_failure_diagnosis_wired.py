"""The work loop hands every journaled failure to one diagnosis session (t-GH-2026)."""

from __future__ import annotations

import argparse
import json
import subprocess
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.agents import diagnosis_engine
from dev_org.agents.diagnosis_engine import ClaudeCodeDiagnosis
from dev_org.commands import diagnosis_wiring, ready_check, work
from dev_org.core.board import BoardIssue
from dev_org.core.failure_diagnosis import DIAGNOSED, NOT_READY, DiagnosisEngine

if TYPE_CHECKING:
    import pytest

_ANSWER = 'Checked.\nDIAGNOSIS: {"result": "issue", "ref": "2100", "cause": "the hunk folder is reused"}'

_Events = list[tuple[str, dict[str, object]]]


class _Engine:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def diagnose(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return _ANSWER


def _sink(
    tmp_path: Path, trace: list[dict[str, object]] | None = None
) -> tuple[diagnosis_wiring.Sink, _Engine, _Events]:
    path = tmp_path / "follow.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in trace or []), encoding="utf-8")
    events: _Events = []
    engine = _Engine()
    sink = diagnosis_wiring.diagnosing_sink(
        diagnosis_wiring.diagnosis_for(lambda name, payload: events.append((name, payload)), engine),
        path,
        run=lambda job: job(),
        today=lambda: "2026-12-20T10:00:00+00:00",
    )
    return sink, engine, events


def _diagnosed(events: _Events) -> list[dict[str, object]]:
    return [payload for name, payload in events if name == DIAGNOSED]


def test_one_unexplained_delivery_failure_gives_exactly_one_diagnosis(tmp_path: Path) -> None:
    sink, engine, events = _sink(tmp_path)
    sink("loop.picked", {"external_id": 7, "title": "t"})
    failure: dict[str, object] = {
        "issue": "7",
        "reason": "the report names no test for criterion 2",
        "head": "abc",
    }
    sink("loop.refused", failure)
    sink("loop.refused", dict(failure))
    found = _diagnosed(events)
    assert len(found) == 1
    assert found[0]["result"] == "issue"
    assert found[0]["ref"] == "2100"
    assert len(engine.prompts) == 1
    assert "loop.picked" in engine.prompts[0]
    assert [name for name, _ in events].count("loop.refused") == 2


def test_a_timeout_gives_no_diagnosis(tmp_path: Path) -> None:
    sink, engine, events = _sink(tmp_path)
    sink("loop.refused", {"issue": "7", "reason": "the engine timed out after 1378 seconds"})
    assert _diagnosed(events) == []
    assert engine.prompts == []


def test_a_failure_diagnosed_before_a_restart_is_not_diagnosed_again(tmp_path: Path) -> None:
    earlier: dict[str, object] = {
        "event_type": DIAGNOSED,
        "occurred_at": "2026-12-20T09:00:00+00:00",
        "payload": {"step": "loop.refused", "subject": "issue:7", "outcome": "broken", "state": ""},
    }
    sink, engine, _ = _sink(tmp_path, [earlier])
    sink("loop.refused", {"issue": "7", "reason": "broken"})
    assert engine.prompts == []


def test_the_worker_runs_each_step_off_the_loop_thread() -> None:
    done: list[int] = []
    worker = diagnosis_wiring.InOrder()
    finished = threading.Event()
    names: list[str] = []
    worker(lambda: done.append(1))

    def last() -> None:
        done.append(2)
        names.append(threading.current_thread().name)
        finished.set()

    worker(last)
    assert finished.wait(5)
    assert done == [1, 2]
    assert names == ["failure-diagnosis"]


def test_the_work_loop_sink_carries_the_claude_code_engine() -> None:
    text = (Path(work.__file__)).read_text(encoding="utf-8")
    assert "diagnosis_wiring.diagnosing_sink(" in text
    assert "ClaudeCodeDiagnosis(" in text
    engine: DiagnosisEngine = ClaudeCodeDiagnosis()
    assert callable(engine.diagnose)


def test_the_loop_journals_a_filed_issue_the_ready_check_refuses(tmp_path: Path) -> None:
    events: _Events = []
    diagnosis = diagnosis_wiring.diagnosis_for(
        lambda name, payload: events.append((name, payload)),
        _Engine(),
        readiness=lambda number: [f"#{number} has no `ready` label"],
    )
    sink = diagnosis_wiring.diagnosing_sink(
        diagnosis, tmp_path / "follow.jsonl", run=lambda job: job(), today=lambda: "2026-12-20T10:00:00+00:00"
    )
    sink("loop.refused", {"issue": "7", "reason": "the report names no test", "head": "abc"})
    found = [payload for name, payload in events if name == NOT_READY]
    assert found == [{"issue": "2100", "reasons": ["#2100 has no `ready` label"], "step": "loop.refused"}]


def test_the_work_loop_asks_the_ready_check_of_a_filed_issue() -> None:
    text = (Path(work.__file__)).read_text(encoding="utf-8")
    assert "readiness=lambda number: ready_check.issue_reasons(args.repo, number)" in text


def test_the_ready_check_reasons_name_a_missing_ready_label(monkeypatch: pytest.MonkeyPatch) -> None:
    issue = BoardIssue(
        external_id="2129", title="t", labels=frozenset({"type:delivery", "prio:1"}), body="## Why\n\nx\n"
    )
    monkeypatch.setattr(ready_check, "_read_one_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(ready_check, "_read_peers", lambda _repo, _number: [])
    assert any("ready" in reason for reason in ready_check.issue_reasons("o/r", "2129"))
    monkeypatch.setattr(ready_check, "_read_one_issue", lambda _repo, _number: None)
    assert ready_check.issue_reasons("o/r", "2129") == ["no such issue"]


def test_the_claude_code_session_gives_nothing_when_it_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/claude")

    def slow(*_args: object, **_kwargs: object) -> object:
        command = "claude"
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr("subprocess.run", slow)
    assert diagnosis_engine.run_session("p", None, 1) == ""


def test_the_claude_code_session_returns_its_final_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/claude")
    monkeypatch.setattr(
        "subprocess.run",
        lambda *_a, **_k: subprocess.CompletedProcess([], 0, stdout=_ANSWER, stderr=""),
    )
    assert diagnosis_engine.run_session("p", None, 1) == _ANSWER


def test_the_loop_takes_the_daily_diagnoses_from_the_flow_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_file = tmp_path / "settings.toml"
    settings_file.write_text("[flow]\ndiagnoses_per_day = 45\n", encoding="utf-8")
    monkeypatch.setattr("dev_org.settings.PROJECT_SETTINGS_FILE", settings_file)
    assert diagnosis_wiring.diagnosis_for(lambda _n, _p: None, _Engine()).daily_limit == 45


def test_thirty_diagnoses_a_day_without_a_setting(tmp_path: Path) -> None:
    assert diagnosis_wiring.daily_limit(tmp_path / "missing.toml") == 30
    bad = tmp_path / "bad.toml"
    bad.write_text("[flow]\ndiagnoses_per_day = 'many'\n", encoding="utf-8")
    assert diagnosis_wiring.daily_limit(bad) == 30


def test_the_work_loop_itself_diagnoses_as_many_failures_a_day_as_the_settings_say(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_file = tmp_path / "settings.toml"
    settings_file.write_text("[flow]\ndiagnoses_per_day = 45\n", encoding="utf-8")
    monkeypatch.setattr("dev_org.settings.PROJECT_SETTINGS_FILE", settings_file)
    built: list[int] = []

    def spy(diagnosis: object, *_args: object, **_kwargs: object) -> diagnosis_wiring.Sink:
        built.append(getattr(diagnosis, "daily_limit", 0))
        return lambda _name, _payload: None

    monkeypatch.setattr(diagnosis_wiring, "diagnosing_sink", spy)
    vars(work)["_loop_events"](argparse.Namespace(repo="owner/repo"))
    assert built == [45]
