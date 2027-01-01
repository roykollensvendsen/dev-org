"""``dev-org log --since`` and ``--until`` read every form the log page lists (LOG-R20, issue #6617).

The page lists five forms: a clock time, a day, a day with a time (local,
``Z`` or an offset, seconds optional), a number of seconds, minutes, hours
or days before now, and ``today``/``yesterday``. The module fills a log of
its own once, with one event every 20 minutes from three days before now to
one day after, and each test reads the events the command's ``--json``
output keeps. Every event sits at half a minute past, and the bounds that
count back from now fall about seven minutes from an event, so no bound
falls on an event by accident of the clock.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.observe.log.log import make_record
from dev_org.service.journal.sinks import records
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: Events are this far apart, and this many of them cover four days: three
#: before now and one after, so today and yesterday always hold events,
#: even just after midnight, when the night's checks run.
STEP = timedelta(minutes=20)
COUNT = 4 * 24 * 3
#: The newest event stands this far after the one a few minutes before now.
AHEAD = timedelta(days=1) - STEP
#: The number of the event about two hours before now: a clock time names
#: it as today, or as yesterday just after midnight, and both mean it.
TWO_HOURS_AGO = COUNT - 1 - AHEAD // STEP - 6
IDLE = {"reason": "nothing_ready", "waiting": [], "held_by": [], "running": [], "repeat": False}
PLUS_ONE = timezone(timedelta(hours=1))


@dataclass(frozen=True)
class Events:
    """The fixed set of events: number 0 is the oldest, each later one STEP after."""

    now: datetime
    newest: datetime

    def at(self, number: int) -> datetime:
        """The moment of event ``number``."""
        return self.newest - STEP * (COUNT - 1 - number)

    def from_(self, bound: datetime) -> set[int]:
        """The numbers of the events at or after ``bound``."""
        return {number for number in range(COUNT) if self.at(number) >= bound}


@pytest.fixture(scope="module")
def _log_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The folder of the module's own log, shared so the events are written once."""
    return tmp_path_factory.mktemp("log")


@pytest.fixture(autouse=True)
def _own_log(_log_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test reads the module's own log, never the operator's."""
    monkeypatch.setenv("DEVORG_LOG_DIR", str(_log_dir))
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)


@pytest.fixture(scope="module")
def events(_log_dir: Path) -> Events:
    """Write the fixed set of events into the module's own log, once."""
    now = datetime.now().astimezone()
    base = now.replace(second=30, microsecond=0) - timedelta(minutes=7)
    fixed = Events(now=now, newest=base + AHEAD)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DEVORG_LOG_DIR", str(_log_dir))
        patch.setattr(records, "durable_event_sink", lambda: None)
        store = log_store()
        for number in range(COUNT):
            moment = fixed.at(number).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            record = make_record(
                "loop.idle", "example/shop", IDLE, occurred_at=moment, text=f"event {number:03d}"
            )
            store.append(record)
    return fixed


def _shown(capsys: pytest.CaptureFixture[str], *line: str) -> set[int]:
    """The numbers of the events ``dev-org log --json`` shows for ``line``."""
    capsys.readouterr()
    assert cli.main(["log", "--json", *line]) == 0
    rows = [json.loads(text) for text in capsys.readouterr().out.splitlines()]
    return {int(row["text"].removeprefix("event ")) for row in rows}


def _day_start(moment: datetime) -> datetime:
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def _clock(fixed: Events) -> tuple[str, datetime]:
    moment = fixed.at(TWO_HOURS_AGO)
    return f"{moment:%H:%M}", moment.replace(second=0)


def _clock_seconds(fixed: Events) -> tuple[str, datetime]:
    moment = fixed.at(TWO_HOURS_AGO)
    return f"{moment:%H:%M:%S}", moment


def _day(fixed: Events) -> tuple[str, datetime]:
    start = _day_start(fixed.now) - timedelta(days=1)
    return f"{start:%Y-%m-%d}", start


def _local(fixed: Events) -> tuple[str, datetime]:
    moment = fixed.at(100)
    return f"{moment:%Y-%m-%dT%H:%M}", moment.replace(second=0)


def _local_seconds(fixed: Events) -> tuple[str, datetime]:
    moment = fixed.at(100)
    return f"{moment:%Y-%m-%dT%H:%M:%S}", moment


def _utc(fixed: Events) -> tuple[str, datetime]:
    moment = fixed.at(120).replace(second=0)
    return f"{moment.astimezone(UTC):%Y-%m-%dT%H:%MZ}", moment


def _offset(fixed: Events) -> tuple[str, datetime]:
    moment = fixed.at(140).replace(second=0)
    return f"{moment.astimezone(PLUS_ONE):%Y-%m-%dT%H:%M}+01:00", moment


def _ago(text: str, length: timedelta) -> Callable[[Events], tuple[str, datetime]]:
    return lambda fixed: (text, fixed.now - length)


def _named(text: str, days_back: int) -> Callable[[Events], tuple[str, datetime]]:
    return lambda fixed: (text, _day_start(fixed.now) - timedelta(days=days_back))


#: Each form the page lists, and the moment it means for the fixed events.
FORMS: dict[str, Callable[[Events], tuple[str, datetime]]] = {
    "HH:MM": _clock,
    "HH:MM:SS": _clock_seconds,
    "YYYY-MM-DD": _day,
    "YYYY-MM-DDTHH:MM": _local,
    "YYYY-MM-DDTHH:MM:SS": _local_seconds,
    "YYYY-MM-DDTHH:MMZ": _utc,
    "YYYY-MM-DDTHH:MM+01:00": _offset,
    "seconds": _ago("7200s", timedelta(seconds=7200)),
    "minutes": _ago("90m", timedelta(minutes=90)),
    "hours": _ago("2h", timedelta(hours=2)),
    "days": _ago("1d", timedelta(days=1)),
    "today": _named("today", 0),
    "yesterday": _named("yesterday", 1),
}


@pytest.mark.parametrize("form", FORMS)
def test_since_takes_each_listed_form(form: str, events: Events, capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 1: --since in each form shows the events from its moment on, that moment included."""
    text, bound = FORMS[form](events)
    expected = events.from_(bound)
    assert 0 < len(expected) < COUNT
    assert _shown(capsys, "--since", text) == expected


@pytest.mark.parametrize("form", FORMS)
def test_until_takes_each_listed_form(form: str, events: Events, capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 2: --until in each form shows the events before its moment, that moment left out."""
    text, bound = FORMS[form](events)
    expected = set(range(COUNT)) - events.from_(bound)
    assert 0 < len(expected) < COUNT
    # Without --since only the newest 200 are shown (LOG-R18), so the oldest
    # event's moment opens the window and every event before the bound shows.
    since = f"{events.at(0):%Y-%m-%dT%H:%M:%S}"
    assert _shown(capsys, "--since", since, "--until", text) == expected


def test_since_and_until_together_show_only_the_events_between(
    events: Events, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: --since and --until in different forms keep only what lies between the two."""
    since_text, since_at = FORMS["yesterday"](events)
    until_text, until_at = FORMS["hours"](events)
    expected = events.from_(since_at) - events.from_(until_at)
    assert expected
    assert _shown(capsys, "--since", since_text, "--until", until_text) == expected
    # The same moment on both sides gives an empty view: --since keeps it, --until leaves it out.
    same = f"{events.at(100):%Y-%m-%dT%H:%M:%S}"
    assert _shown(capsys, "--since", same, "--until", same) == set()


@pytest.mark.usefixtures("events")
@pytest.mark.parametrize("flag", ["--since", "--until"])
@pytest.mark.parametrize("typed", ["teatime", "tomorrow", "2w", "9am", "12/01/2026", "2026-12-01 09:00"])
def test_a_form_the_page_does_not_list_is_refused(
    flag: str, typed: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: an unlisted form ends with exit code 2, nothing on stdout, and at most three error lines."""
    assert cli.main(["log", flag, typed]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert 0 < len(lines) <= 3
    assert lines[0] == f'error: cannot read "{typed}" as a time for {flag}'
