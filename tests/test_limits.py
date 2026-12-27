"""The loop's limits, read from the settings' ``[limits]`` table (t-GH-696).

Every limit the loop respects is a constant in the code today; this delivery
reads the seven ``[limits]`` lines of ``~/.config/dev-org/config.toml`` so an
operator can change them without a new version (DEL-R11). The acceptance:

- AC1 — each of the seven lines is read from the ``[limits]`` table, and an
  absent line keeps the value the table gives.
- AC2 — a file that cannot be read, an unknown key or a value that does not
  parse starts nothing, names the file, line and key, and exits 1.
- AC3 — a temporary settings folder with ``attempt_time = "5m"`` shows an
  attempt given 5 minutes.

The pure parsing lives in ``core.limits``; ``settings.load_limits`` owns the
file read (ADR-DEV-012: the core never reaches into the filesystem). The
delivery wires ``attempt_time`` into the attempt's engine budget.
"""

from __future__ import annotations

import argparse
import itertools
import json
import threading
from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import issue

from dev_org import attempt_time, board_wiring, cli, delivery_wiring, settings
from dev_org.commands import evidence_split
from dev_org.commands.diagnose import read_trace
from dev_org.core import limits, split_evidence
from dev_org.core.board_loop import BoardLoop
from dev_org.core.delivery import DeliveryRunner
from dev_org.core.flow import diagnosis as flow_diagnosis
from dev_org.gateway.service import OperationJournal
from dev_org.runtime.capacity import Machine, count_places, minimums_from
from dev_org.sinks import records as sinks_records

if TYPE_CHECKING:
    import pathlib

#: The file name these pure tests hand the parser; the value is only carried on
#: an error message, so a bare name keeps the tests portable and lint-clean.
_PSEUDO_FILE = "config.toml"


# -- parse_duration ----------------------------------------------------------


@pytest.mark.parametrize(("text", "expect"), [("5m", 300), ("90s", 90), ("2h", 7200)])
def test_durations_parse_to_whole_seconds(text: str, expect: int) -> None:
    """A duration is a whole number above zero followed by s, m or h (DEL-R11)."""
    assert limits.parse_duration(text, key="attempt_time") == expect


@pytest.mark.parametrize("bad", ["0m", "-3m", "fast", "5", "5x", "", "  "])
def test_a_duration_that_does_not_parse_is_refused(bad: str) -> None:
    """Anything not matched is a LimitsError, not a silent fallback (AC2)."""
    with pytest.raises(limits.LimitsError):
        limits.parse_duration(bad, key="attempt_time")


# -- AC1: seven lines read, an absent line keeps the default -----------------


def test_the_seven_lines_have_the_defaults_when_there_is_no_limits_table() -> None:
    """A settings file with no ``[limits]`` table means every default (DEL-R11)."""
    parsed = limits.parse_limits('[project]\nmodel = "a"\n', file=_PSEUDO_FILE)
    assert parsed.look_every_s == 60
    assert parsed.attempt_time_s == 30 * 60
    assert parsed.attempts_per_issue == 3
    assert parsed.running_at_once == 2
    assert parsed.quiet_after_s == 10 * 60
    assert parsed.local_checks_time_s == 30 * 60
    assert parsed.checks_time_s == 60 * 60


def test_seven_lines_are_all_read_from_the_table() -> None:
    """Every one of the seven keys resolves to the settings' own value."""
    table = (
        "[limits]\n"
        'look_every = "90s"\n'
        'attempt_time = "40m"\n'
        "attempts_per_issue = 4\n"
        "running_at_once = 3\n"
        'quiet_after = "15m"\n'
        'local_checks_time = "45m"\n'
        'checks_time = "2h"\n'
    )
    parsed = limits.parse_limits(table, file=_PSEUDO_FILE)
    assert parsed.look_every_s == 90
    assert parsed.attempt_time_s == 40 * 60
    assert parsed.attempts_per_issue == 4
    assert parsed.running_at_once == 3
    assert parsed.quiet_after_s == 15 * 60
    assert parsed.local_checks_time_s == 45 * 60
    assert parsed.checks_time_s == 2 * 60 * 60


def test_an_absent_line_keeps_only_its_own_default() -> None:
    """A table that sets some lines leaves the others at their defaults."""
    parsed = limits.parse_limits('[limits]\nattempt_time = "5m"\n', file=_PSEUDO_FILE)
    assert parsed.attempt_time_s == 300
    assert parsed.look_every_s == 60  # absent -> default
    assert parsed.running_at_once == 2  # absent -> default
    assert parsed.checks_time_s == 60 * 60  # absent -> default


def test_an_empty_file_means_the_defaults() -> None:
    """An empty settings file has no ``[limits]`` table, so every default holds."""
    parsed = limits.parse_limits("", file=_PSEUDO_FILE)
    assert parsed.attempt_time_s == 30 * 60
    assert parsed.look_every_s == 60


# -- AC2: an unknown key, an unparseable value, an unreadable file -----------


def test_an_unknown_key_names_the_file_line_and_key() -> None:
    """A key that is not one of the seven is refused with its location (AC2)."""
    with pytest.raises(limits.LimitsError) as caught:
        limits.parse_limits('[limits]\nattempt_timee = "5m"\n', file=_PSEUDO_FILE)
    error = caught.value
    assert error.file == _PSEUDO_FILE
    assert error.line == 2
    assert error.key == "attempt_timee"
    assert error.is_unknown_key
    assert _PSEUDO_FILE in str(error)
    assert "line 2" in str(error)


def test_an_unparseable_duration_names_the_file_line_and_key() -> None:
    """A value that does not parse as a duration is refused with its location."""
    with pytest.raises(limits.LimitsError) as caught:
        limits.parse_limits('[limits]\nattempt_time = "fast"\n', file=_PSEUDO_FILE)
    error = caught.value
    assert error.file == _PSEUDO_FILE
    assert error.line == 2
    assert error.key == "attempt_time"
    assert "attempt_time" in str(error)
    assert "line 2" in str(error)


def test_an_unparseable_count_names_the_file_line_and_key() -> None:
    """A count that is not a positive whole number is refused with its location."""
    with pytest.raises(limits.LimitsError) as caught:
        limits.parse_limits('[limits]\nrunning_at_once = "two"\n', file=_PSEUDO_FILE)
    assert caught.value.key == "running_at_once"
    assert caught.value.line == 2
    assert caught.value.file == _PSEUDO_FILE


def test_a_settings_file_that_cannot_be_parsed_as_toml_is_refused() -> None:
    """A file whose own TOML does not parse starts nothing and names the file."""
    with pytest.raises(limits.LimitsError) as caught:
        limits.parse_limits("[limits]\nattempt_time = =5m\n", file=_PSEUDO_FILE)
    assert _PSEUDO_FILE in str(caught.value)


def test_a_settings_file_that_cannot_be_read_names_the_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """An unreadable settings file is refused at the service boundary (AC2)."""
    unreadable = tmp_path / "config.toml"
    unreadable.mkdir()  # a directory cannot be read as text -> an OSError
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", unreadable)
    with pytest.raises(limits.LimitsError) as caught:
        settings.load_limits()
    assert str(unreadable) in str(caught.value)
    assert "cannot be read" in str(caught.value)


def test_a_missing_settings_file_means_the_defaults(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """An absent settings file has no ``[limits]`` table, so every default holds.

    A delivery already refuses a missing file for its missing ``[project]
    model``; the limits reading treats an absent file as "no limits configured"
    (DEL-R11's absent line), not as an unreadable one.
    """
    missing = tmp_path / "config.toml"
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", missing)
    loaded = settings.load_limits()
    assert loaded.attempt_time_s == 30 * 60
    assert loaded.look_every_s == 60


def test_the_work_command_starts_nothing_and_exits_one_on_a_bad_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys
) -> None:
    """A bad settings file stops ``dev-org work`` before the first look (AC2).

    ``work`` reads the ``[limits]`` table before it fetches the board, so an
    unknown key is refused by naming the file, line and key and returning 1 —
    nothing is started. The loop's label step is the only side effect before
    the read, so it is set aside for the test.
    """
    settings_file = tmp_path / "config.toml"
    settings_file.write_text('[limits]\nattempt_timee = "5m"\n', encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", settings_file)
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)

    args = argparse.Namespace(
        repo="owner/repo",
        loop=False,
        interval=None,
        max_concurrent=None,
        max_cycles=None,
        dry_run=False,
    )
    code = cli.work(args)

    assert code == 1
    out = capsys.readouterr().out
    assert str(settings_file) in out  # the refusal names the file
    assert "attempt_timee" in out  # ... and the key
    assert "line 2" in out  # ... and the line


# -- AC3: attempt_time = "5m" in a temporary settings_file folder -----------------


def test_a_temporary_settings_folder_with_attempt_time_gives_that_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """``attempt_time = "5m"`` in a temp settings folder gives the attempt 300 s."""
    settings_file = tmp_path / "config.toml"
    settings_file.write_text('[limits]\nattempt_time = "5m"\n', encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", settings_file)
    loaded = settings.load_limits()
    assert loaded.attempt_time_s == 300


def test_the_delivery_runner_is_given_the_attempt_time_from_the_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """AC3 end to end: the attempt's engine budget comes from the settings.

    ``attempt_time`` flows from the ``[limits]`` table into the
    ``DeliveryRunner.engine_budget_s``, so an attempt in a settings folder that
    names ``attempt_time = "5m"`` is given five minutes.
    """
    settings_file = tmp_path / "config.toml"
    settings_file.write_text(
        '[project]\nmodel = "engy/test-model"\n[limits]\nattempt_time = "5m"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", settings_file)

    recorded: dict[str, object] = {}

    class RecordingRunner(DeliveryRunner):
        """A runner double: records its bindings, delivers nothing."""

        def __init__(self, **kwargs: object) -> None:
            recorded.update(kwargs)
            super().__init__(**kwargs)  # type: ignore[arg-type]

        def deliver(self, *, external_id: str, attempt_id: str | None = None) -> dict[str, object]:
            del external_id, attempt_id
            return {"external_id": "GH-1", "pr": "PR-1", "branch": "devorg-branch"}

    monkeypatch.setattr(delivery_wiring, "DeliveryRunner", RecordingRunner)
    _wire_delivery_entry(monkeypatch, tmp_path)

    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    assert delivery_wiring._run_delivery(args, external_id="GH-77") == 0  # noqa: SLF001 - direct entry test
    assert recorded["engine_budget_s"] == 300


# ---------------------------------------------------------------------------


def _wire_delivery_entry(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """Point the delivery entry's outside world at doubles (t-GH-615, t-GH-436)."""
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(settings, "PEM_FILE", pem)
    monkeypatch.setattr(settings, "read_key", staticmethod(lambda _name: "1234"))

    class DummyAdapter:
        """The minimal delivery gateway surface the entry touches."""

    monkeypatch.setattr(board_wiring, "GitHubAdapter", staticmethod(lambda **_: DummyAdapter()))
    monkeypatch.setattr(delivery_wiring, "_durable_operation_journal", staticmethod(OperationJournal))

    def make_engine(**kwargs: object) -> object:  # noqa: ARG001 - the engine is not exercised
        return object()

    monkeypatch.setattr("dev_org.engine_facts.opencode_adapter", lambda: make_engine)
    monkeypatch.setattr(sinks_records, "durable_event_sink", lambda: None)
    monkeypatch.setattr(delivery_wiring, "apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(
        delivery_wiring, "record_session_start", staticmethod(lambda _start=None, _durable=None, **_: None)
    )
    keys = tmp_path / "keys.env"
    keys.write_text("ENGY_API_KEY=sk-engy\n", encoding="utf-8")
    monkeypatch.setattr(settings, "KEYS_FILE", keys)


def test_the_loop_notices_an_issue_that_keeps_running_to_its_time() -> None:
    """Two attempts in a row near their 22 minutes (issue #1478's evidence) are seen."""
    assert limits.keeps_running_to_time([1265, 1221], 1320)
    assert not limits.keeps_running_to_time([1265], 1320)
    assert not limits.keeps_running_to_time([1265, 300], 1320)
    assert not limits.keeps_running_to_time([1265, 1221], 0)


def test_an_issue_that_keeps_running_to_its_time_gets_more_time() -> None:
    """The next attempt gets twice the time once the pattern is seen, and only then."""
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    assert limits.attempt_time_for(base, [1265, 1221]) == 2 * 1320
    assert limits.attempt_time_for(base, [1265, 400]) == 1320
    assert limits.attempt_time_for(base, []) == 1320


# -- issue #1539: issue #1512 ran to its time three times, unnoticed ----------


def _attempt_events(issue: int, attempt: str, start: str, end: str, *, pr: bool) -> list[str]:
    """A started attempt and its end, as two trace lines."""
    started = {"event_type": "delivery.started", "attempt_id": attempt, "occurred_at": start}
    payload = {"external_id": f"GH-{issue}", "pr_opened": pr, "draft": pr}
    ended = {"event_type": "delivery.ended", "attempt_id": attempt, "occurred_at": end, "payload": payload}
    return [json.dumps(started), json.dumps(ended)]


def test_the_delivery_start_gives_an_issue_that_keeps_running_out_more_time(tmp_path: pathlib.Path) -> None:
    """Issue #1512's three attempts (1226 s, 1206 s, 1592 s of 1320 s) double the next one's time."""
    trace = tmp_path / "follow.jsonl"
    lines = [
        *_attempt_events(1512, "a-1", "2026-12-18T06:00:00+00:00", "2026-12-18T06:20:26+00:00", pr=True),
        *_attempt_events(1512, "a-2", "2026-12-18T06:30:00+00:00", "2026-12-18T06:50:06+00:00", pr=False),
        *_attempt_events(1512, "a-3", "2026-12-18T07:00:00+00:00", "2026-12-18T07:26:32+00:00", pr=True),
        *_attempt_events(77, "b-1", "2026-12-18T06:00:00+00:00", "2026-12-18T06:21:00+00:00", pr=True),
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    assert flow_diagnosis.issue_durations(read_trace(trace), 1512) == [1226, 1206, 1592]
    assert attempt_time.for_issue(base, trace, "GH-1512", read=read_trace) == 2 * 1320
    assert attempt_time.for_issue(base, trace, "GH-77", read=read_trace) == 1320
    assert attempt_time.for_issue(base, tmp_path / "absent.jsonl", "GH-1512", read=read_trace) == 1320


def test_the_loop_notices_one_attempt_that_ran_past_its_whole_time() -> None:
    """Issue #1542's single attempt (1475 s of 1320 s) is enough; a near miss alone is not."""
    assert limits.keeps_running_to_time([1475], 1320)
    assert limits.keeps_running_to_time([300, 1320], 1320)
    assert not limits.keeps_running_to_time([1300], 1320)
    assert not limits.keeps_running_to_time([1475, 300], 1320)
    assert not limits.keeps_running_to_time([], 1320)


def test_the_delivery_start_gives_an_issue_that_ran_past_its_time_more_time(tmp_path: pathlib.Path) -> None:
    """Issue #1542 ran one attempt 1475 s against 1320 s; its next attempt gets twice the time."""
    trace = tmp_path / "follow.jsonl"
    start, end = "2026-12-18T08:30:00+00:00", "2026-12-18T08:54:35+00:00"
    lines = _attempt_events(1542, "a-t-GH-1542", start, end, pr=True)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    assert flow_diagnosis.issue_durations(read_trace(trace), 1542) == [1475]
    assert attempt_time.for_issue(base, trace, "GH-1542", read=read_trace) == 2 * 1320


# -- issue #1583: late by the diagnosis, unseen against a 30-minute time ------


def test_the_loop_notices_lateness_the_diagnosis_sees_under_a_longer_set_time() -> None:
    """Issue #1512 ran 1589 s and 1420 s; late against 1320 s, not against 30 minutes."""
    base = limits.parse_limits('[limits]\nattempt_time = "30m"\n')
    assert limits.attempt_time_for(base, [1589, 1420]) == 1800
    assert limits.attempt_time_for(base, [1589, 1420], judged_s=1320) == 2 * 1800
    assert limits.attempt_time_for(base, [1589, 400], judged_s=1320) == 1800
    assert limits.attempt_time_for(base, [1589, 1420], judged_s=3600) == 1800


def test_the_delivery_start_gives_issue_1512_more_time_under_a_30_minute_time(tmp_path: pathlib.Path) -> None:
    """The delivery start doubles a 30-minute time after attempts the diagnosis calls late."""
    trace = tmp_path / "follow.jsonl"
    lines = [
        *_attempt_events(
            1512,
            "a-t-GH-1512-d61497eecbb1",
            "2026-12-18T11:18:17+00:00",
            "2026-12-18T11:44:46+00:00",
            pr=True,
        ),
        *_attempt_events(
            1512,
            "a-t-GH-1512-b0e60ccac19d",
            "2026-12-18T11:47:07+00:00",
            "2026-12-18T12:10:47+00:00",
            pr=True,
        ),
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = limits.parse_limits('[limits]\nattempt_time = "30m"\n')
    assert flow_diagnosis.issue_durations(read_trace(trace), 1512) == [1589, 1420]
    assert attempt_time.for_issue(base, trace, "GH-1512", read=read_trace) == 2 * 1800


# -- issue #1619: issue #1595 ran 1504 s against the diagnosis's 1320 s -------


def test_the_loop_answers_issue_1595_running_to_its_time_and_lets_go_after(tmp_path: pathlib.Path) -> None:
    """One attempt of 1504 s doubles the next time; a short attempt after it brings the set time back."""
    trace = tmp_path / "follow.jsonl"
    base = limits.parse_limits('[limits]\nattempt_time = "30m"\n')
    first = _attempt_events(1595, "a-1", "2026-12-18T13:40:16+00:00", "2026-12-18T14:05:20+00:00", pr=True)
    trace.write_text("\n".join(first) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1595) == [1504]
    assert attempt_time.for_issue(base, trace, "GH-1595", read=read_trace) == 2 * 1800
    second = _attempt_events(1595, "a-2", "2026-12-18T14:07:50+00:00", "2026-12-18T14:18:07+00:00", pr=True)
    trace.write_text("\n".join([*first, *second]) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1595) == [1504, 617]
    assert attempt_time.for_issue(base, trace, "GH-1595", read=read_trace) == 1800


# -- issue #1644: issue #1586 ran 1378 s against the diagnosis's 1320 s -------


def test_the_loop_gives_issue_1586_more_time_after_it_ran_past_1320_s(tmp_path: pathlib.Path) -> None:
    """Two shorter attempts (996 s, 1127 s) change nothing; the third, 1378 s, doubles the next time."""
    trace = tmp_path / "follow.jsonl"
    base = limits.parse_limits('[limits]\nattempt_time = "30m"\n')
    runs = [
        ("a-t-GH-1586-777316ea3189", "2026-12-18T13:11:27+00:00", "2026-12-18T13:28:03+00:00"),
        ("a-t-GH-1586-f0eb42d191f7", "2026-12-18T16:06:27+00:00", "2026-12-18T16:25:14+00:00"),
        ("a-t-GH-1586-57a6eda79cd7", "2026-12-18T17:27:12+00:00", "2026-12-18T17:50:10+00:00"),
    ]
    lines: list[str] = []
    for attempt, start, end in runs[:2]:
        lines += _attempt_events(1586, attempt, start, end, pr=True)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1586) == [996, 1127]
    assert attempt_time.for_issue(base, trace, "GH-1586", read=read_trace) == 1800
    lines += _attempt_events(1586, *runs[2], pr=True)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1586) == [996, 1127, 1378]
    assert attempt_time.for_issue(base, trace, "GH-1586", read=read_trace) == 2 * 1800


# -- issue #1723: issue #1668 ran to its time three times, more time no help --


def test_the_loop_notices_issue_1668_keeps_running_to_its_time(tmp_path: pathlib.Path) -> None:
    """Issue #1668's first attempt doubles the time; the third says more time did not help."""
    trace = tmp_path / "follow.jsonl"
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    runs = [
        ("a-t-GH-1668-f1cc73af6dbc", "2026-12-18T20:44:52+00:00", "2026-12-18T21:07:31+00:00"),
        ("a-t-GH-1668-c505943fbae6", "2026-12-18T21:21:57+00:00", "2026-12-18T21:44:14+00:00"),
        ("a-t-GH-1668-944018b19521", "2026-12-18T22:08:36+00:00", "2026-12-18T22:45:32+00:00"),
    ]
    lines = _attempt_events(1668, *runs[0], pr=True)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1668) == [1359]
    assert attempt_time.for_issue(base, trace, "GH-1668", read=read_trace) == 2 * 1320
    assert not limits.needs_split([1359], 1320)
    for run in runs[1:]:
        lines += _attempt_events(1668, *run, pr=True)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    durations = flow_diagnosis.issue_durations(read_trace(trace), 1668)
    assert durations == [1359, 1337, 2216]
    assert attempt_time.for_issue(base, trace, "GH-1668", read=read_trace) == 2 * 1320
    assert limits.needs_split(durations, 1320)


# -- issue #1757: issue #1738 ran to its time twice ---------------------------


def test_the_loop_notices_issue_1738_keeps_running_to_its_time(tmp_path: pathlib.Path) -> None:
    """Issue #1738's two attempts (1237 s, 1216 s of 1320 s) double the next one's time."""
    trace = tmp_path / "follow.jsonl"
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    first = ("a-t-GH-1738-0dae7b6ed787", "2026-12-19T00:22:01+00:00", "2026-12-19T00:42:38+00:00")
    second = ("a-t-GH-1738-7643f13046d3", "2026-12-19T01:30:42+00:00", "2026-12-19T01:50:58+00:00")
    lines = _attempt_events(1738, *first, pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1738) == [1237]
    assert attempt_time.for_issue(base, trace, "GH-1738", read=read_trace) == 1320
    lines += _attempt_events(1738, *second, pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    durations = flow_diagnosis.issue_durations(read_trace(trace), 1738)
    assert durations == [1237, 1216]
    assert attempt_time.for_issue(base, trace, "GH-1738", read=read_trace) == 2 * 1320
    assert not limits.needs_split(durations, 1320)
    assert limits.needs_split([*durations, 2600], 1320)


def test_an_issue_that_stops_running_to_its_time_needs_no_split() -> None:
    """A short attempt after the extra time, or one late attempt alone, is no reason to split."""
    assert not limits.needs_split([1359, 600], 1320)
    assert not limits.needs_split([600, 1359], 1320)
    assert not limits.needs_split([], 1320)
    assert not limits.needs_split([1359, 1337], 0)


# -- issue #1479: lanes idle because each delivery claimed four cores ---------


def test_a_delivery_needs_one_core_by_default_and_the_operator_can_change_it() -> None:
    """The cores one delivery needs is a ``[limits]`` line, one when absent (issue #1563)."""
    assert limits.parse_limits("").cores_per_delivery == 1
    assert limits.parse_limits("[limits]\ncores_per_delivery = 6\n").cores_per_delivery == 6
    with pytest.raises(limits.LimitsError, match="cores_per_delivery"):
        limits.parse_limits("[limits]\ncores_per_delivery = 0\n")


def test_the_loop_on_a_twelve_core_machine_fills_four_lanes_without_no_place(tmp_path: pathlib.Path) -> None:
    """Issue #1479's machine: 12 cores held the loop to 3 lanes; now 4 lanes start and none is refused."""
    gib = 1024**3
    machine = Machine(cores=12, free_memory=64 * gib, free_disk={str(tmp_path): 500 * gib})
    need = minimums_from(limits.parse_limits(""), tmp_path, tmp_path)
    release = threading.Event()
    events: list[tuple[str, dict[str, object]]] = []
    board = [
        issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in range(1, 5)
    ]
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _chosen: release.wait(timeout=5),
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=4,
        places=lambda: count_places(machine, need),
    )
    threading.Timer(1.0, release.set).start()
    starts = loop.run(max_cycles=4, sleep=lambda _s: None, interval_s=0)
    assert starts == 4
    assert not [kind for kind, _ in events if kind == "loop.no_place"]


# -- issue #1563: a pick found no place because cores held a lane idle --------


def test_the_loop_on_a_two_core_machine_fills_both_default_lanes_without_no_place(
    tmp_path: pathlib.Path,
) -> None:
    """Two cores at two each gave one place under ``running_at_once = 2``; now both lanes start."""
    gib = 1024**3
    machine = Machine(cores=2, free_memory=64 * gib, free_disk={str(tmp_path): 500 * gib})
    parsed = limits.parse_limits("")
    need = minimums_from(parsed, tmp_path, tmp_path)
    assert count_places(machine, need).count >= parsed.running_at_once
    release = threading.Event()
    events: list[tuple[str, dict[str, object]]] = []
    board = [
        issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in range(1, 3)
    ]
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _chosen: release.wait(timeout=5),
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=parsed.running_at_once,
        places=lambda: count_places(machine, need),
    )
    threading.Timer(1.0, release.set).start()
    starts = loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0)
    assert starts == 2
    assert not [kind for kind, _ in events if kind == "loop.no_place"]


# -- issue #1769: four attempts ran to the engine's time ----------------------


def test_the_loop_gives_each_late_issue_of_lesson_1769_more_time_or_a_split() -> None:
    """Issue #1756 and issue #1738 get more time; issue #1668 is split; issue #1586 waits."""
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    assert limits.time_verdict(base, [1349], judged_s=1320) == "more"
    assert limits.time_verdict(base, [1237, 1216], judged_s=1320) == "more"
    assert limits.time_verdict(base, [1359, 1337, 2216, 1970], judged_s=1320) == "split"
    assert limits.time_verdict(base, [1188], judged_s=1320) == "set"
    assert limits.time_verdict(base, [1188, 1190], judged_s=1320) == "more"
    assert limits.time_verdict(base, [1359, 600], judged_s=1320) == "set"


# -- issue #1781: five attempts ran to the engine's time ----------------------


def test_the_delivery_start_gives_each_late_issue_of_lesson_1781_more_time(tmp_path: pathlib.Path) -> None:
    """Issues #1738, #1764 and #1766 ran past 1320 s once; their next attempt gets twice the time."""
    trace = tmp_path / "follow.jsonl"
    start = "2026-12-19T03:00:00+00:00"
    lines = [
        *_attempt_events(1738, "a-t-GH-1738-dcedbc22fa4f", start, "2026-12-19T03:26:42+00:00", pr=True),
        *_attempt_events(1764, "a-t-GH-1764-9207fbd73410", start, "2026-12-19T03:30:35+00:00", pr=True),
        *_attempt_events(1766, "a-t-GH-1766-3eff8ba22b5c", start, "2026-12-19T03:24:23+00:00", pr=True),
        *_attempt_events(1586, "a-t-GH-1586-11e2f93851fd", start, "2026-12-19T03:19:48+00:00", pr=True),
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    for number, seconds in ((1738, 1602), (1764, 1835), (1766, 1463)):
        assert flow_diagnosis.issue_durations(read_trace(trace), number) == [seconds]
        assert attempt_time.for_issue(base, trace, f"GH-{number}", read=read_trace) == 2 * 1320
    # One near miss (1188 s, 90 percent) is chance; a second one in a row doubles the time.
    assert attempt_time.for_issue(base, trace, "GH-1586", read=read_trace) == 1320
    assert limits.time_verdict(base, [1188, 1188], judged_s=1320) == "more"


def test_issue_1668_that_ran_out_again_with_more_time_is_split() -> None:
    """Issue #1668 ran 2566 s after it had already had twice the time, so more time is not the answer."""
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    assert limits.time_verdict(base, [1359, 1337, 2216, 2566], judged_s=1320) == "split"
    assert limits.time_verdict(base, [2566], judged_s=1320) == "more"


def test_the_loop_split_step_asks_to_split_issue_1668_after_more_time_failed(tmp_path: pathlib.Path) -> None:
    """The loop's split step reads issue #1668's four late attempts and asks for a split, not a fifth try."""
    trace = tmp_path / "follow.jsonl"
    lines = [
        *_attempt_events(1668, "a-1", "2026-12-18T01:00:00+00:00", "2026-12-18T01:22:39+00:00", pr=True),
        *_attempt_events(1668, "a-2", "2026-12-18T02:00:00+00:00", "2026-12-18T02:22:17+00:00", pr=True),
        *_attempt_events(1668, "a-3", "2026-12-18T03:00:00+00:00", "2026-12-18T03:36:56+00:00", pr=True),
        *_attempt_events(1668, "a-4", "2026-12-19T03:00:00+00:00", "2026-12-19T03:42:46+00:00", pr=True),
        *_attempt_events(1738, "b-1", "2026-12-19T03:00:00+00:00", "2026-12-19T03:26:42+00:00", pr=True),
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = limits.parse_limits('[limits]\nattempt_time = "30m"\n')
    late = evidence_split.time_split_issues(base, ["1668", "1738", "GH-x"], trace)
    # Issue #1738 ran out once and gets more time; issue #1668 already had it and is split.
    assert late == ("1668",)
    endings = evidence_split.with_time_outs({"1738": []}, late)
    assert split_evidence.split_unfinished_reasons(endings["1668"])
    assert not split_evidence.split_unfinished_reasons(endings["1738"])


# -- issue #1810: two attempts of issue #1790 ran to the engine's time --------


def test_the_delivery_start_gives_issue_1790_more_time_after_two_late_runs(tmp_path: pathlib.Path) -> None:
    """Issue #1790 ran 1238 s and 1274 s of 1320 s; the loop sees it and doubles its next attempt's time."""
    trace = tmp_path / "follow.jsonl"
    first, second = "a-t-GH-1790-2e4dbbca6849", "a-t-GH-1790-a330dea408c1"
    lines = [
        *_attempt_events(1790, first, "2026-12-19T06:11:00+00:00", "2026-12-19T06:31:38+00:00", pr=True),
        *_attempt_events(1790, second, "2026-12-19T06:40:00+00:00", "2026-12-19T07:01:14+00:00", pr=False),
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1790) == [1238, 1274]
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    # One late attempt alone was chance, so the second attempt kept the set time.
    assert attempt_time.for_issue(base, trace, "GH-1790", read=read_trace) == 2 * 1320
    assert limits.time_verdict(base, [1238], judged_s=1320) == "set"
    assert limits.time_verdict(base, [1238, 1274], judged_s=1320) == "more"
    # Under the default 30-minute time the diagnosis's 1320 s is what judges lateness.
    default = limits.parse_limits("")
    assert attempt_time.for_issue(default, trace, "GH-1790", read=read_trace) == 2 * 1800
    # The loop's split step lets issue #1790 have its more time before asking for a split.
    assert evidence_split.time_split_issues(base, ["1790"], trace) == ()


# -- issue #1840: four attempts ran to the engine's time ----------------------


def test_the_loop_gives_the_late_issues_of_lesson_1840_the_time_they_need(tmp_path: pathlib.Path) -> None:
    """Issues #1779, #1822 and #1824 ran past 1320 s and get twice the time; issue #1830 came near it once."""
    trace = tmp_path / "follow.jsonl"
    start = "2026-12-19T08:00:00+00:00"
    lines = [
        *_attempt_events(1779, "a-t-GH-1779-b65755daab98", start, "2026-12-19T08:31:01+00:00", pr=True),
        *_attempt_events(1822, "a-t-GH-1822-fa7d37da85a2", start, "2026-12-19T08:27:42+00:00", pr=True),
        *_attempt_events(1824, "a-t-GH-1824-9d546e385d61", start, "2026-12-19T08:25:18+00:00", pr=True),
        *_attempt_events(1830, "a-t-GH-1830-d8c85c37c8a9", start, "2026-12-19T08:20:07+00:00", pr=True),
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    for number, seconds in ((1779, 1861), (1822, 1662), (1824, 1518)):
        assert flow_diagnosis.issue_durations(read_trace(trace), number) == [seconds]
        assert attempt_time.for_issue(base, trace, f"GH-{number}", read=read_trace) == 2 * 1320
    # Issue #1830 used 1207 s, over 90 percent: one near miss is chance, a second one doubles the time.
    assert flow_diagnosis.issue_durations(read_trace(trace), 1830) == [1207]
    assert attempt_time.for_issue(base, trace, "GH-1830", read=read_trace) == 1320
    assert limits.time_verdict(base, [1207, 1207], judged_s=1320) == "more"
    # None of them has had more time yet, so the loop's split step asks for no split.
    assert evidence_split.time_split_issues(base, ["1779", "1822", "1824", "1830"], trace) == ()
    # Should issue #1779 run out again with twice the time, the next verdict is a split.
    assert limits.time_verdict(base, [1861, 1700, 2700], judged_s=1320) == "split"


# -- issue #1877: three attempts of issue #1558 ran to the engine's time ------


def test_the_loop_split_step_asks_to_split_issue_1558_after_three_late_runs(tmp_path: pathlib.Path) -> None:
    """Issue #1558 ran 1497 s, then 2033 s and 1989 s with twice the time, so the loop asks for a split."""
    trace = tmp_path / "follow.jsonl"
    first, second, third = "a-t-GH-1558-b6b8c2e1ce29", "a-t-GH-1558-d071dcfe2070", "a-t-GH-1558-f09747e573e5"
    lines = [
        *_attempt_events(1558, first, "2026-12-19T09:00:00+00:00", "2026-12-19T09:24:57+00:00", pr=True),
        *_attempt_events(1558, second, "2026-12-19T10:00:00+00:00", "2026-12-19T10:33:53+00:00", pr=True),
        *_attempt_events(1558, third, "2026-12-19T11:00:00+00:00", "2026-12-19T11:33:09+00:00", pr=False),
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1558) == [1497, 2033, 1989]
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    # The first late run already doubled the time; the second ran past 1320 s again with it.
    assert limits.time_verdict(base, [1497], judged_s=1320) == "more"
    assert limits.time_verdict(base, [1497, 2033], judged_s=1320) == "split"
    # The loop's split step reads the trace and asks for a split instead of a fourth long attempt.
    late = evidence_split.time_split_issues(base, ["1558"], trace)
    assert late == ("1558",)
    endings = evidence_split.with_time_outs({}, late)
    assert split_evidence.split_unfinished_reasons(endings["1558"])


# -- issue #1885: two attempts of issue #1797 ran to the engine's time --------


def test_the_loop_gives_issue_1797_more_time_after_two_late_runs(tmp_path: pathlib.Path) -> None:
    """Issue #1797 ran 1193 s and 1220 s of 1320 s, both over 90 percent; the next gets twice the time."""
    trace = tmp_path / "follow.jsonl"
    first, second = "a-t-GH-1797-94c68d04c7ee", "a-t-GH-1797-d39f395aecf8"
    lines = _attempt_events(1797, first, "2026-12-19T07:00:00+00:00", "2026-12-19T07:19:53+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    # One late attempt alone is chance: the second attempt kept the set time.
    assert flow_diagnosis.issue_durations(read_trace(trace), 1797) == [1193]
    assert attempt_time.for_issue(base, trace, "GH-1797", read=read_trace) == 1320
    lines += _attempt_events(1797, second, "2026-12-19T08:00:00+00:00", "2026-12-19T08:20:20+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    durations = flow_diagnosis.issue_durations(read_trace(trace), 1797)
    assert durations == [1193, 1220]
    # The second late run in a row is the pattern: the delivery start doubles the time.
    assert attempt_time.for_issue(base, trace, "GH-1797", read=read_trace) == 2 * 1320
    assert limits.time_verdict(base, durations, judged_s=1320) == "more"
    # It has not had the more time yet, so the split step waits; a third late run asks for a split.
    assert evidence_split.time_split_issues(base, ["1797"], trace) == ()
    assert limits.time_verdict(base, [*durations, 2500], judged_s=1320) == "split"


# -- issue #1901: one attempt of issue #1822 ran to the engine's time ---------


def test_the_loop_gives_issue_1822_more_time_then_a_split_by_default(tmp_path: pathlib.Path) -> None:
    """Issue #1822 ran 1662 s of 1320 s: next attempt gets twice the time, a late one after that a split."""
    trace = tmp_path / "follow.jsonl"
    first, second = "a-t-GH-1822-fa7d37da85a2", "a-t-GH-1822-0f1e2d3c4b5a"
    lines = _attempt_events(1822, first, "2026-12-19T08:00:00+00:00", "2026-12-19T08:27:42+00:00", pr=True)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1822) == [1662]
    # Under the default 30-minute time the diagnosis's 1320 s still judges lateness.
    default = limits.parse_limits("")
    assert attempt_time.for_issue(default, trace, "GH-1822", read=read_trace) == 2 * 1800
    assert evidence_split.time_split_issues(default, ["1822"], trace) == ()
    # Should the attempt with twice the time run past 1320 s again, the split step asks for a split.
    lines += _attempt_events(1822, second, "2026-12-19T16:00:00+00:00", "2026-12-19T16:40:00+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert evidence_split.time_split_issues(default, ["1822"], trace) == ("1822",)


# -- issue #1920: three attempts of issue #1833 ran to the engine's time ------


def test_the_loop_split_step_asks_to_split_issue_1833_after_three_late_runs(tmp_path: pathlib.Path) -> None:
    """Issue #1833 ran 1237 s, 1572 s and 1627 s against 1320 s, so the loop asks for a split."""
    trace = tmp_path / "follow.jsonl"
    first, second, third = "a-t-GH-1833-ff5ab705bc87", "a-t-GH-1833-8d44010feda8", "a-t-GH-1833-bda0f55d65cf"
    lines = [
        *_attempt_events(1833, first, "2026-12-19T10:00:00+00:00", "2026-12-19T10:20:37+00:00", pr=False),
        *_attempt_events(1833, second, "2026-12-19T11:00:00+00:00", "2026-12-19T11:26:12+00:00", pr=True),
        *_attempt_events(1833, third, "2026-12-19T12:00:00+00:00", "2026-12-19T12:27:07+00:00", pr=False),
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    durations = flow_diagnosis.issue_durations(read_trace(trace), 1833)
    assert durations == [1237, 1572, 1627]
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    # The second run went past its whole time, so the third got twice the time and ran late again.
    assert limits.time_verdict(base, durations[:2], judged_s=1320) == "more"
    assert limits.time_verdict(base, durations, judged_s=1320) == "split"
    # Whatever order the three ran in, the loop reaches a split by the third.
    for order in itertools.permutations(durations):
        assert limits.time_verdict(base, list(order), judged_s=1320) == "split"
    # The loop's split step reads the trace and asks for a split instead of a fourth long attempt.
    late = evidence_split.time_split_issues(base, ["1833"], trace)
    assert late == ("1833",)
    assert split_evidence.split_unfinished_reasons(evidence_split.with_time_outs({}, late)["1833"])


# -- issue #1965: one attempt of issue #1935 ran to the engine's time ---------


def test_the_loop_gives_issue_1935_more_time_after_it_ran_2297_s(tmp_path: pathlib.Path) -> None:
    """Issue #1935 ran 2297 s of 1320 s: the delivery start gives twice the time, a late rerun a split."""
    trace = tmp_path / "follow.jsonl"
    first, second = "a-t-GH-1935-2255d6f9025a", "a-t-GH-1935-0a1b2c3d4e5f"
    lines = _attempt_events(1935, first, "2026-12-19T20:00:00+00:00", "2026-12-19T20:38:17+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert flow_diagnosis.issue_durations(read_trace(trace), 1935) == [2297]
    for base in (limits.parse_limits('[limits]\nattempt_time = "22m"\n'), limits.parse_limits("")):
        assert attempt_time.for_issue(base, trace, "GH-1935", read=read_trace) == 2 * base.attempt_time_s
        assert evidence_split.time_split_issues(base, ["1935"], trace) == ()
    lines += _attempt_events(1935, second, "2026-12-20T08:00:00+00:00", "2026-12-20T08:40:00+00:00", pr=False)
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert evidence_split.time_split_issues(limits.parse_limits(""), ["1935"], trace) == ("1935",)
