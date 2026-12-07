"""The one-issue views: show, transcript and doctor (CLI-R22 to CLI-R24).

These pin the contract of issue t-GH-395 at the commands themselves, with
the board, the log, the engine's session store and the clock replaced by the
seams of the command modules:

- ``show`` prints the issue, the read line, then the rows in the page's
  order, and a row with no answer yet says so in words.
- ``transcript`` prints the newest five entries of the newest attempt,
  oldest first, under a header that says whose account it is, with every
  secret as ``[REDACTED]`` and no environment value or file content.
- ``doctor`` makes the checks DEL-R32 names, one row each, with the state in
  a column as wide as the widest shown plus two, in DEL-E2 order then notes
  then what is missing, and exits 1 only when a delivery needs what is
  missing.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from dev_org import cli, cli_view, service
from dev_org.commands import doctor as doctor_module
from dev_org.commands import show as show_module
from dev_org.commands import transcript as transcript_module
from dev_org.core.board import BoardIssue

#: The moment the reference story is read: 2026-12-02, 09:31 UTC.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC).astimezone()


def _files(*names: str) -> str:
    """An issue body whose "Expected files" list names the files."""
    return "## Expected files\n\n" + "".join(f"- {name}\n" for name in names)


def _event(kind: str, minutes: int, **payload: object) -> SimpleNamespace:
    """One durable event, at a moment before NOW."""
    return SimpleNamespace(
        event_type=f"delivery.{kind}",
        occurred_at=NOW - timedelta(minutes=minutes),
        payload=payload,
    )


def _attempt(attempt_id: str, status: str, *, started: int, ended: int | None = None) -> SimpleNamespace:
    """One attempt of the story."""
    return SimpleNamespace(
        id=attempt_id,
        status=status,
        started_at=NOW - timedelta(minutes=started),
        ended_at=NOW - timedelta(minutes=ended) if ended is not None else None,
    )


RUNNING = _attempt("a-1", "running", started=10)
EVENTS = [
    _event("started", 10, engine="opencode", model="deepseek-v4-flash", node="local"),
    _event("committed", 4, subject="Format every price with two decimals", files=4),
    _event("edited", 1, message="edited shop/templates/cart.html"),
]

STORE = SimpleNamespace(
    all_tasks=lambda: [SimpleNamespace(id="t-GH-13", external_id="13")],
    attempts_for_task=lambda _task: [RUNNING],
    events_for_attempt=lambda _attempt_id: list(EVENTS),
)


def _issue(
    number: str,
    title: str,
    *,
    labels: tuple[str, ...] = (),
    blocked: tuple[str, ...] = (),
    pr: bool = False,
) -> BoardIssue:
    """One issue of the story."""
    return BoardIssue(
        external_id=number,
        title=title,
        labels=frozenset(labels),
        has_open_pr=pr,
        body=_files(f"src/shop/{number}.py"),
        blocked_by=frozenset(blocked),
    )


STORY = [
    _issue("12", "An empty cart says so instead of showing a blank page", labels=("ready",), pr=True),
    _issue("13", "Prices show two decimals everywhere", labels=("ready", "prio:2")),
    _issue("14", "Checkout keeps the cart when the connection drops", labels=("ready",), blocked=("12",)),
]


@pytest.fixture(autouse=True)
def story_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The story at a fixed moment: clock and board held for every command."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    for module in (show_module, transcript_module, doctor_module):
        monkeypatch.setattr(module, "_now", lambda: NOW)


# --------------------------------------------------------------------------
# CLI-R22: show
# --------------------------------------------------------------------------


def _run_show(number: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setattr(show_module, "_board", lambda _repo: list(STORY))
    monkeypatch.setattr(show_module, "_store", lambda: STORE)
    assert cli.main(["show", number]) == 0
    return capsys.readouterr().out.splitlines()


def test_show_prints_the_rows_in_the_pages_order(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = _run_show("13", capsys, monkeypatch)
    assert lines[0] == "● #13 Prices show two decimals everywhere"
    assert ", read " in lines[1]
    rows = [
        line.split()[0]
        for line in lines
        if line[:1].isalpha()
        and line.split()[0]
        in {"state", "attempt", "used", "branch", "commits", "checks", "PR", "latest", "you"}
    ]
    assert rows == ["state", "attempt", "used", "branch", "commits", "checks", "PR", "latest", "you"]


def test_show_says_in_words_when_a_row_has_no_answer_yet(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = _run_show("13", capsys, monkeypatch)
    text = "\n".join(lines)
    assert "used     not reported yet" in text
    assert "checks   not run yet" in text
    assert "PR       none yet" in text


def test_show_waiting_issue_shows_waits_and_ready(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = _run_show("14", capsys, monkeypatch)
    text = "\n".join(lines)
    assert "state    waiting for #12 to merge" in text
    assert "waits    " in text
    assert "ready    2 of 3: marked ready, lists its files; missing: #12 is still open" in text


def test_show_running_issue_names_the_attempt_and_the_latest(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "\n".join(_run_show("13", capsys, monkeypatch))
    assert "attempt  1, 0 of 3 failed: opencode, deepseek-v4-flash, local" in text
    assert f"latest   {cli_view.clock(EVENTS[-1].occurred_at)} edited edited shop/templates/cart.html" in text
    assert "you      nothing is asked of you" in text


# --------------------------------------------------------------------------
# CLI-R23: transcript
# --------------------------------------------------------------------------


def _message(message_id: str, kind: str, text: str, minutes: int) -> dict[str, object]:
    """One message of the engine's store, with its creation time."""
    created = int((NOW - timedelta(minutes=minutes)).timestamp() * 1000)
    data = {"time": {"created": created}}
    if kind == "user":
        data["text"] = text
    return {"id": message_id, "type": kind, "data": json.dumps(data)}


def _part(message_id: str, kind: str, minutes: int, **data: object) -> dict[str, object]:
    """One part of an assistant message."""
    created = int((NOW - timedelta(minutes=minutes)).timestamp() * 1000)
    return {"message_id": message_id, "type": kind, "data": json.dumps({"time": {"start": created}, **data})}


ENTRIES = [
    _message("m1", "user", "Do the delivery", 20),
    _message("m2", "assistant", "", 19),
    _part("m2", "text", 19, text="I will look at the cart page."),
    _part(
        "m2",
        "tool",
        18,
        name="bash",
        state={"input": {"command": "PAYMENT_KEY=sk-live-1234567890123456 pytest"}},
    ),
    _part("m2", "reasoning", 18, text="The hidden reasoning."),
    _message("m3", "user", "Keep the currency symbol", 10),
    _message("m4", "assistant", "", 9),
    _part("m4", "text", 9, text="Done."),
]
MESSAGES = [entry for entry in ENTRIES if "id" in entry]
PARTS = [entry for entry in ENTRIES if "message_id" in entry]
SESSION_STORE = SimpleNamespace(
    messages=lambda _session_id: list(MESSAGES),
    parts=lambda _session_id: list(PARTS),
)


@pytest.fixture
def transcript_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine's session store and the task's recorded session."""
    monkeypatch.setattr(
        transcript_module,
        "_session_record",
        lambda _task_id: {"session_id": "ses-1", "engine": "acp"},
    )
    monkeypatch.setattr(transcript_module, "_history_store", lambda: SESSION_STORE)
    monkeypatch.setattr(
        transcript_module, "_title", lambda _number, _repo: "Prices show two decimals everywhere"
    )
    monkeypatch.setattr(service, "transcript_supported", lambda _engine: True)


def test_transcript_shows_the_newest_five_oldest_first_with_a_header(
    capsys: pytest.CaptureFixture[str],
    transcript_env: None,  # noqa: ARG001 - the fixture sets the story
) -> None:
    assert cli.main(["transcript", "13"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "● #13 Prices show two decimals everywhere"
    assert lines[2] == "the newest attempt, as the engine tells it"
    assert lines[3] == "the last 5 of 5 entries; for all of them:"
    assert lines[4] == "  dev-org transcript 13 --all"
    entries = [line for line in lines if line[:2].isdigit()]
    assert len(entries) == 5
    assert entries[0].startswith(cli_view.clock(NOW - timedelta(minutes=20)))
    assert entries[-1].startswith(cli_view.clock(NOW - timedelta(minutes=9)))


def test_transcript_redacts_secrets_environment_values_and_file_content(
    capsys: pytest.CaptureFixture[str],
    transcript_env: None,  # noqa: ARG001 - the fixture sets the story
) -> None:
    assert cli.main(["transcript", "13"]) == 0
    text = capsys.readouterr().out
    assert "sk-live" not in text
    assert "PAYMENT_KEY=[REDACTED]" in text
    assert "hidden reasoning" not in text
    assert "[REDACTED]" in text


def test_transcript_all_adds_the_reasoning_and_every_entry(
    capsys: pytest.CaptureFixture[str],
    transcript_env: None,  # noqa: ARG001 - the fixture sets the story
) -> None:
    assert cli.main(["transcript", "13", "--all"]) == 0
    text = capsys.readouterr().out
    assert "all 6 entries" in text
    assert "thinks" in text
    assert "The hidden reasoning." in text


# --------------------------------------------------------------------------
# CLI-R24: doctor
# --------------------------------------------------------------------------


def _checks() -> list[doctor_module.Check]:
    """A story with one of each state, in a mixed order."""
    return [
        doctor_module.Check("program", "ok", "version 1.0.0, installed"),
        doctor_module.Check(
            "model",
            "MISSING",
            "deepseek refuses: no credit left",
            ("add credit at the provider, then:", "dev-org start"),
        ),
        doctor_module.Check("isolation", "note", "the engine runs as your user, with no container."),
        doctor_module.Check("log", "ok", "the log store answers"),
    ]


def _run_doctor(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> tuple[int, list[str]]:
    monkeypatch.setattr(doctor_module, "_checks_", _checks)
    code = cli.main(["doctor"])
    return code, capsys.readouterr().out.splitlines()


def test_doctor_names_each_check_with_its_state_and_finding(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, lines = _run_doctor(capsys, monkeypatch)
    assert code == 1
    assert lines[0] == "1 of 14 missing: model, 1 note"
    rows = [line for line in lines if line.startswith("  ")]
    assert rows[0].startswith("  program     ok")
    assert rows[1].startswith("  log         ok")
    assert rows[2].startswith("  isolation   note")
    assert rows[3].startswith("  model       MISSING  deepseek refuses")
    assert "add credit at the provider, then:" in "\n".join(lines)
    assert "  dev-org start" in lines


def test_doctor_state_column_is_the_widest_state_plus_two(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _code, lines = _run_doctor(capsys, monkeypatch)
    row = next(line for line in lines if "MISSING" in line)
    before_state = row.index("MISSING")
    after_state = row.index("deepseek")
    assert after_state - before_state == len("MISSING") + 2


def test_doctor_with_only_notes_exits_zero_and_says_all_in_place(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        doctor_module,
        "_checks_",
        lambda: [
            doctor_module.Check("program", "ok", "fine"),
            doctor_module.Check("isolation", "note", "risk"),
        ],
    )
    assert cli.main(["doctor"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "all 14 in place, 1 note"


def test_doctor_never_exits_three_when_a_source_is_down(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        doctor_module,
        "_checks_",
        lambda: [doctor_module.Check("log", "MISSING", "the log store does not answer")],
    )
    assert cli.main(["doctor"]) == 0
    assert "all 14 in place" in capsys.readouterr().out
