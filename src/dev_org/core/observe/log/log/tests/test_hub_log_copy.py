"""A hub's log is copied as written and rebuilt from the copy (t-GH-913).

DEL-R60 and ADR-DEV-030 ask that a hub's log, its only record (LOG-R1), be
copied to a second folder as it is written. Criterion 1 pins the copy made on
every append, and that a copy that cannot be written never fails the store.
Criterion 2 pins ``dev-org reconstruct --from-copy``, which writes a lost
store back from the copy without any database credentials.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.observe.log.log import LOG_DIR_ENV, STORE_FILENAME, make_record
from dev_org.core.observe.log.log_copy import CopiedLogStore
from dev_org.foundation.state.forms import CONFIG_DIR_ENV
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    import pathlib


def _picked(issue: int) -> object:
    """One picked record, as the loop writes it."""
    title = f"Task {issue}"
    return make_record(
        "delivery.picked",
        "example/shop",
        {"title": title, "priority": 1, "reason": "highest_priority"},
        issue=issue,
        text=title,
    )


def _records(page: str) -> list[str]:
    """The log page without its header, which names the clock time it was read at."""
    return [line for line in page.splitlines() if ", read " not in line]


@pytest.fixture
def hub(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> tuple[pathlib.Path, pathlib.Path]:
    """A hub whose settings name a ``[log] copy`` folder; its log and copy places."""
    config = tmp_path / "config"
    config.mkdir()
    copy = tmp_path / "mounted" / "copy"
    (config / "config.toml").write_text(f'[log]\ncopy = "{copy}"\n', encoding="utf-8")
    log = tmp_path / "state" / "log"
    monkeypatch.setenv(CONFIG_DIR_ENV, str(config))
    monkeypatch.setenv(LOG_DIR_ENV, str(log))
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    return log, copy


# -- criterion 1: every append is copied, and a lost copy catches up ----------


def test_every_append_reaches_the_copy_in_order(hub: tuple[pathlib.Path, pathlib.Path]) -> None:
    """AC1: after each append the copy holds exactly the store's lines, in order."""
    log, copy = hub
    store = log_store()
    assert isinstance(store, CopiedLogStore)
    for issue in (1, 2, 3):
        store.append(_picked(issue))
        assert (copy / STORE_FILENAME).read_bytes() == (log / STORE_FILENAME).read_bytes()
    assert len((copy / STORE_FILENAME).read_text(encoding="utf-8").splitlines()) == 3


def test_an_unwritable_copy_warns_once_and_catches_up(
    hub: tuple[pathlib.Path, pathlib.Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: the store write succeeds with one warning; missed lines arrive next time."""
    log, copy = hub
    store = log_store()
    store.append(_picked(1))
    capsys.readouterr()
    blocker = copy.parent
    (copy / STORE_FILENAME).unlink()
    copy.rmdir()
    blocker.rmdir()
    blocker.write_text("not a folder", encoding="utf-8")  # the copy folder cannot be made

    stored = store.append(_picked(2))

    assert stored.seq == 2
    _out, err = capsys.readouterr()
    warnings = [line for line in err.splitlines() if line.startswith("warning:")]
    assert len(warnings) == 1
    assert str(copy) in warnings[0]

    blocker.unlink()
    store.append(_picked(3))
    assert (copy / STORE_FILENAME).read_bytes() == (log / STORE_FILENAME).read_bytes()
    assert len((copy / STORE_FILENAME).read_text(encoding="utf-8").splitlines()) == 3


def test_no_copy_setting_keeps_the_plain_store(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``[log] copy`` the hub writes the one store file, as before."""
    monkeypatch.setenv(CONFIG_DIR_ENV, str(tmp_path / "config"))
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    assert not isinstance(log_store(), CopiedLogStore)


# -- criterion 2: the store is rebuilt from the copy --------------------------


def test_reconstruct_from_copy_writes_a_lost_store_back(
    hub: tuple[pathlib.Path, pathlib.Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: a removed store comes back from the copy, the log reads the same, twice is once."""
    log, _copy = hub
    store = log_store()
    for issue in (1, 2, 3):
        store.append(_picked(issue))
    before = (log / STORE_FILENAME).read_bytes()
    capsys.readouterr()
    assert cli.main(["log"]) == 0
    shown_before = capsys.readouterr().out

    (log / STORE_FILENAME).unlink()
    assert cli.main(["reconstruct", "--from-copy"]) == 0
    assert "3 record(s)" in capsys.readouterr().out
    assert (log / STORE_FILENAME).read_bytes() == before
    assert cli.main(["log"]) == 0
    assert _records(capsys.readouterr().out) == _records(shown_before)

    assert cli.main(["reconstruct", "--from-copy"]) == 0
    assert "0 record(s)" in capsys.readouterr().out
    assert (log / STORE_FILENAME).read_bytes() == before


def test_reconstruct_from_copy_refuses_a_store_the_copy_lacks(
    hub: tuple[pathlib.Path, pathlib.Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: a store holding a record the copy lacks is left alone, said, and exit 1."""
    log, copy = hub
    store = log_store()
    store.append(_picked(1))
    store.append(_picked(2))
    first = (copy / STORE_FILENAME).read_text(encoding="utf-8").splitlines(keepends=True)[0]
    (copy / STORE_FILENAME).write_text(first, encoding="utf-8")
    before = (log / STORE_FILENAME).read_bytes()
    capsys.readouterr()

    assert cli.main(["reconstruct", "--from-copy"]) == 1

    assert "changed nothing" in capsys.readouterr().out
    assert (log / STORE_FILENAME).read_bytes() == before
