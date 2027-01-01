"""``dev-org log --follow`` first prints what ``dev-org log`` prints (LOG-R19).

An operator who switches to ``--follow`` must see the same history they
just read, and then every event that reaches the log after it. Both runs
go through the command line on one test log of their own, and a planted
log at the operator's place proves that neither run reads it or writes it
(LOG-R9).
"""

from __future__ import annotations

import types
from datetime import UTC, datetime, tzinfo

from dev_org import cli
from dev_org.core.observe.log import log as log_core
from dev_org.core.observe.log.log import LOG_DIR_ENV, FileLogStore, make_record, operator_place
from dev_org.entries.cli.cli_shell import SIGINT_CODE
from dev_org.entries.commands import log as log_cmd
from dev_org.entries.commands.log import log_follow
from dev_org.foundation.state import forms

#: The moment both runs read the log at, so their first line names one time.
READ_AT = datetime(2026, 12, 2, 8, 40, tzinfo=UTC)


class _FrozenClock(datetime):
    """A ``datetime`` whose ``now`` is always the reading time of this test."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:
        """The reading time, in the zone asked for."""
        return READ_AT if tz is None else READ_AT.astimezone(tz)


def _picked(issue: int, title: str, when: str):
    """One picked record for ``issue`` at the moment ``when``."""
    return make_record(
        "delivery.picked",
        "example/shop",
        {"title": title, "priority": 1, "reason": "highest_priority"},
        issue=issue,
        occurred_at=when,
        text=title,
    )


def _isolated_log(tmp_path, monkeypatch) -> tuple[FileLogStore, bytes]:
    """A test log of its own, and a planted operator log the runs must leave alone."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "test-log"))
    monkeypatch.setattr(log_cmd, "datetime", _FrozenClock)
    planted = operator_place() / "events.jsonl"
    planted.parent.mkdir(parents=True)
    planted_line = _picked(99, "The operator's own event", "2026-12-02T08:00:00Z").to_json_line()
    planted.write_text(f"{planted_line.rstrip()}\n", encoding="utf-8")
    store = FileLogStore(tmp_path / "test-log")
    store.append(_picked(11, "The cart total includes shipping", "2026-12-02T08:10:00Z"))
    store.append(_picked(12, "Prices show two decimals everywhere", "2026-12-02T08:20:00Z"))
    return store, planted.read_bytes()


def _follow_with_one_new_event(store: FileLogStore, monkeypatch) -> list[int]:
    """Let ``--follow`` poll twice: a new event before the second, Ctrl-C at the third."""
    polls: list[int] = []

    def wait(_seconds: float) -> None:
        polls.append(len(polls) + 1)
        if len(polls) == 2:
            store.append(_picked(13, "Shipping is free over 500", "2026-12-02T08:35:00Z"))
        if len(polls) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(log_follow, "time", types.SimpleNamespace(sleep=wait))
    return polls


def test_follow_first_prints_the_whole_output_of_log(tmp_path, monkeypatch, capsys) -> None:
    """The first output of ``--follow`` is the whole output without it (LOG-R19)."""
    store, _planted = _isolated_log(tmp_path, monkeypatch)
    assert cli.main(["log"]) == 0
    plain = capsys.readouterr().out
    _follow_with_one_new_event(store, monkeypatch)
    assert cli.main(["log", "--follow"]) == SIGINT_CODE
    followed = capsys.readouterr().out
    assert "The cart total includes shipping" in plain
    assert followed.startswith(plain)


def test_follow_prints_a_new_event_and_ctrl_c_ends_it_cleanly(tmp_path, monkeypatch, capsys) -> None:
    """An event added after the first output is printed, and Ctrl-C ends with no traceback (CLI-R42)."""
    store, _planted = _isolated_log(tmp_path, monkeypatch)
    assert cli.main(["log"]) == 0
    plain = capsys.readouterr().out
    polls = _follow_with_one_new_event(store, monkeypatch)
    assert cli.main(["log", "--follow"]) == SIGINT_CODE
    captured = capsys.readouterr()
    assert polls == [1, 2, 3]
    added = captured.out.removeprefix(plain)
    assert "Shipping is free over 500" in added
    assert "Shipping is free over 500" not in plain
    assert "Traceback" not in captured.out + captured.err
    assert "KeyboardInterrupt" not in captured.out + captured.err


def test_neither_run_reads_or_writes_the_operators_log(tmp_path, monkeypatch, capsys) -> None:
    """Both runs read only the test log; the operator's log is never read or written (LOG-R9)."""
    store, planted = _isolated_log(tmp_path, monkeypatch)
    assert log_core.FileLogStore().place == tmp_path / "test-log"
    assert cli.main(["log"]) == 0
    _follow_with_one_new_event(store, monkeypatch)
    assert cli.main(["log", "--follow"]) == SIGINT_CODE
    out = capsys.readouterr().out
    assert "The operator's own event" not in out
    assert (operator_place() / "events.jsonl").read_bytes() == planted
    assert sorted(path.name for path in operator_place().iterdir()) == ["events.jsonl"]
