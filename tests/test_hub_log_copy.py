"""The hub-log-copy slice (t-GH-913): a hub's log is copied as written.

DEL-R60 and ADR-DEV-030: with ``[log] copy`` in the hub's settings, every
append reaches a second folder too, and ``dev-org reconstruct --from-copy``
writes a lost store back from that copy without database credentials.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org import cli, service
from dev_org.core.log import LOG_DIR_ENV, LogRecord, make_record
from dev_org.core.log_copy import CopiedLogStore
from dev_org.state.forms import CONFIG_DIR_ENV

if TYPE_CHECKING:
    import pathlib


def _picked(issue: int) -> LogRecord:
    """One picked record for ``issue``."""
    title = f"Issue {issue} is picked"
    return make_record(
        "delivery.picked",
        "example/shop",
        {"title": title, "priority": 1, "reason": "highest_priority"},
        issue=issue,
        text=title,
    )


def _hub(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, copy: pathlib.Path) -> pathlib.Path:
    """A hub whose settings name ``copy`` as the log copy; returns the store folder."""
    config = tmp_path / "config"
    config.mkdir()
    (config / "config.toml").write_text(f'[log]\ncopy = "{copy}"\n', encoding="utf-8")
    monkeypatch.setenv(CONFIG_DIR_ENV, str(config))
    store = tmp_path / "log"
    monkeypatch.setenv(LOG_DIR_ENV, str(store))
    monkeypatch.setattr(
        service, "hub_credentialed", lambda: pytest.fail("no database credentials are needed")
    )
    return store


def test_every_append_reaches_the_copy_and_a_missed_one_arrives_later(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: the copy holds the store's lines; an unwritable copy warns once and catches up."""
    blocker = tmp_path / "mount"
    copy = blocker / "copy"
    store_dir = _hub(tmp_path, monkeypatch, copy)
    store = service.log_store()
    assert isinstance(store, CopiedLogStore)

    # While the copy folder cannot be made, the store write still succeeds.
    blocker.write_text("not a folder", encoding="utf-8")
    stored = store.append(_picked(1))
    assert stored.seq == 1
    err = capsys.readouterr().err
    assert err.count("warning:") == 1
    assert str(copy) in err

    # The copy comes back: the missed line arrives with the next append.
    blocker.unlink()
    for issue in (2, 3):
        service.log_store().append(_picked(issue))
        assert (copy / "events.jsonl").read_bytes() == (store_dir / "events.jsonl").read_bytes()
    assert capsys.readouterr().err == ""
    assert [record.issue for record in service.log_store().read_all()] == [1, 2, 3]


def test_reconstruct_from_copy_writes_a_lost_store_back(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: the lost store comes back, ``dev-org log`` reads the same, a second run adds nothing."""
    copy = tmp_path / "copy"
    store_dir = _hub(tmp_path, monkeypatch, copy)
    for issue in (1, 2, 3):
        service.log_store().append(_picked(issue))
    capsys.readouterr()
    assert cli.main(["log"]) == 0
    before = capsys.readouterr().out
    original = (store_dir / "events.jsonl").read_bytes()

    (store_dir / "events.jsonl").unlink()
    assert cli.main(["reconstruct", "--from-copy"]) == 0
    assert "3 line(s)" in capsys.readouterr().out
    assert (store_dir / "events.jsonl").read_bytes() == original
    assert cli.main(["log"]) == 0
    assert capsys.readouterr().out == before

    assert cli.main(["reconstruct", "--from-copy"]) == 0
    assert "0 line(s)" in capsys.readouterr().out
    assert (store_dir / "events.jsonl").read_bytes() == original


def test_reconstruct_from_copy_refuses_when_the_store_holds_more(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: a store record the copy lacks: nothing changes, it says so, exit 1."""
    copy = tmp_path / "copy"
    store_dir = _hub(tmp_path, monkeypatch, copy)
    service.log_store().append(_picked(1))
    (store_dir / "events.jsonl").write_bytes(b"")
    service.log_store().append(_picked(2))
    capsys.readouterr()
    store_before = (store_dir / "events.jsonl").read_bytes()
    copy_before = (copy / "events.jsonl").read_bytes()

    assert cli.main(["reconstruct", "--from-copy"]) == 1
    assert "lacks; nothing was changed" in capsys.readouterr().err
    assert (store_dir / "events.jsonl").read_bytes() == store_before
    assert (copy / "events.jsonl").read_bytes() == copy_before


def test_a_fresh_store_never_overwrites_the_copy(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """After a loss, a new append leaves the copy's history alone and warns."""
    copy = tmp_path / "copy"
    store_dir = _hub(tmp_path, monkeypatch, copy)
    service.log_store().append(_picked(1))
    history = (copy / "events.jsonl").read_bytes()
    (store_dir / "events.jsonl").unlink()
    service.log_store().append(_picked(2))
    assert (copy / "events.jsonl").read_bytes() == history
    assert "does not match the store" in capsys.readouterr().err


def test_without_a_copy_setting_reconstruct_from_copy_says_so(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No ``[log] copy``: the command explains and exits 1."""
    monkeypatch.setenv(CONFIG_DIR_ENV, str(tmp_path / "config"))
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    assert cli.main(["reconstruct", "--from-copy"]) == 1
    assert "no log copy is set" in capsys.readouterr().err
