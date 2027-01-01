"""The hub checks doctor shows and the loop makes before an attempt (DEL-R33)."""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.test_delivery_entry import _entry, _RecordingRunner

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.delivery.steps.delivery import DeliveryRefusal
from dev_org.model.machines import hub_checks
from dev_org.service.hosts import hub_facts
from dev_org.service.journal.sinks import loop_journal
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import pathlib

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


_NO_MODEL = replace(_HEALTHY, model="", key_name=None)
_NO_MODEL_REFUSED = DeliveryRefusal(
    error="GH-7 was not delivered: the hub lacks model",
    why="model: no model is set",
    next="set [project] model in /cfg/config.toml",
    external_id="GH-7",
)
_NO_GIT_REFUSED = DeliveryRefusal(
    error="GH-7 was not delivered: the hub lacks git",
    why="git: git is not installed",
    next="install git for your system",
    external_id="GH-7",
)


@pytest.mark.parametrize(
    ("facts", "needs_model", "expected"),
    [
        pytest.param(_NO_MODEL, True, _NO_MODEL_REFUSED, id="missing-model"),
        pytest.param(_NO_MODEL, False, None, id="engine-brings-its-model"),
        pytest.param(_NO_KEY, False, None, id="engine-brings-its-model-and-needs-no-key"),
        pytest.param(
            replace(_NO_MODEL, git_installed=False), False, _NO_GIT_REFUSED, id="own-model-but-no-git"
        ),
        pytest.param(_HEALTHY, True, None, id="lacks-nothing"),
        pytest.param(replace(_HEALTHY, checks_command=""), True, None, id="project-names-the-checks"),
    ],
)
def test_the_refusal_and_its_journal_record_are_pinned_whole(
    facts: hub_checks.HubFacts, *, needs_model: bool, expected: DeliveryRefusal | None
) -> None:
    """Each hub gives exactly this refusal and exactly this record, or neither (DEL-R33)."""
    journal: list[dict[str, object]] = []
    refused = hub_facts.refused_attempt("GH-7", journal.append, facts, needs_model=needs_model)
    if expected is None:
        assert (refused, journal) == (None, [])
        return
    assert refused is not None
    assert refused.refusal == expected
    moment = datetime.fromisoformat(str(journal[0].pop("occurred_at")))
    assert moment.utcoffset() == timedelta(0)
    assert journal == [
        {
            "event_type": "delivery.refused",
            "task_id": "t-GH-7",
            "title": "GH-7",
            "source": "dev-org-loop",
            "payload": {"reason": expected.why, "detail": expected.next},
        }
    ]


def test_a_refused_attempt_without_an_issue_names_no_task() -> None:
    journal: list[dict[str, object]] = []
    assert hub_facts.refused_attempt("", journal.append, _NO_MODEL) is not None
    assert [record["task_id"] for record in journal] == [""]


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


def test_no_function_that_reads_or_refuses_on_the_hub_facts_is_over_complexity_ten() -> None:
    """The refusal once did four jobs in one function; it may not grow back (issue #2717)."""
    path = Path(hub_facts.__file__)
    functions = PythonAdapter().read(path.parents[1], path).functions
    assert functions, "the measure found no functions, so it proves nothing"
    too_complex = {
        function.name: function.complexity for function in functions if (function.complexity or 0) > 10
    }
    assert too_complex == {}
