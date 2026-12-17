"""A dry run gives the verdict a real start would give, and writes nothing (DEL-R34)."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli, hub_facts, service
from dev_org.cli_shell import CliError
from dev_org.commands import dry_run
from dev_org.core import hub_checks
from dev_org.core.board import BoardIssue

if TYPE_CHECKING:
    import pathlib

_GOOD = hub_checks.HubFacts(
    git_installed=True,
    app_id_set=True,
    pem_present=True,
    keys_file="keys.env",
    pem_file="dev-org-app.pem",
    model="engy/m",
    key_name=None,
    key_reason=None,
    checks_command="make check",
    settings_file="settings.toml",
)


def _issue(labels: frozenset[str]) -> BoardIssue:
    return BoardIssue(
        external_id="17",
        title="The order confirmation shows the delivery date",
        labels=labels,
        body=(
            "## Why\n\nAn email should show the date.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
            "## Expected files\n\n- shop/templates/order.html\n\n## Depends on\n\n- nothing\n"
        ),
    )


_CLEAR = _issue(frozenset({"ready", "type:delivery", "prio:1"}))
_UNREADY = _issue(frozenset({"type:delivery", "prio:1"}))


@pytest.fixture
def board(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> list[BoardIssue]:
    """A fresh hub with a fake board; the test fills the list."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    issues: list[BoardIssue] = []
    monkeypatch.setattr(service, "_fetch_open_issues", lambda _repo: list(issues))
    monkeypatch.setattr(service, "_loop_disk_pause_reason", lambda: None)
    monkeypatch.setattr(hub_facts, "read", lambda: _GOOD)
    return issues


def test_as_dry_run_changes_only_the_verb() -> None:
    """The reason stays word for word; only the past tense turns conditional."""
    assert hub_checks.as_dry_run("#17 was refused: not ready") == "#17 would be refused: not ready"
    assert hub_checks.as_dry_run("GH-1 was not delivered: x") == "GH-1 would not be delivered: x"


def test_deliver_dry_run_gives_the_real_refusal(
    board: list[BoardIssue], capsys: pytest.CaptureFixture[str]
) -> None:
    """An issue the real start refuses is refused by the dry run, same reason and exit."""
    board.append(_UNREADY)
    real = cli.main(["deliver", "--issue", "17"])
    real_err = capsys.readouterr().err
    dry = cli.main(["deliver", "--issue", "17", "--dry-run"])
    dry_err = capsys.readouterr().err
    assert real == dry == 1
    assert "#17 was refused:" in real_err
    assert dry_err == real_err.replace("was refused", "would be refused")


def test_deliver_dry_run_refuses_an_issue_off_the_board(
    board: list[BoardIssue], capsys: pytest.CaptureFixture[str]
) -> None:
    """An issue not on the board is the same no-such-issue answer as the real start."""
    assert not board
    assert cli.main(["deliver", "--issue", "99", "--dry-run"]) == 1
    assert "#99 is not on the board" in capsys.readouterr().err


def test_deliver_dry_run_refuses_on_a_hub_that_lacks_something(
    board: list[BoardIssue], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hub checks the attempt makes are made too, and framed as would-be."""
    board.append(_CLEAR)
    monkeypatch.setattr(hub_facts, "read", lambda: replace(_GOOD, git_installed=False))
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 1
    err = capsys.readouterr().err
    assert "GH-17 would not be delivered: the hub lacks git" in err


def test_deliver_dry_run_names_a_clear_issue(
    board: list[BoardIssue], capsys: pytest.CaptureFixture[str]
) -> None:
    """A clear issue on a whole hub would be delivered, exit 0."""
    board.append(_CLEAR)
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 0
    assert "would deliver GH-17" in capsys.readouterr().out


def test_work_dry_run_exits_one_when_nothing_is_clear(
    board: list[BoardIssue], capsys: pytest.CaptureFixture[str]
) -> None:
    """No clear issue is exit 1, as the real pass gives."""
    board.append(_UNREADY)
    assert dry_run.work("example/shop") == 1
    assert "no clear eligible issue" in capsys.readouterr().out


def test_work_dry_run_refuses_on_a_hub_that_lacks_something(
    board: list[BoardIssue], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chosen issue meets the hub checks an attempt would make."""
    board.append(_CLEAR)
    monkeypatch.setattr(hub_facts, "read", lambda: replace(_GOOD, pem_present=False))
    with pytest.raises(CliError) as caught:
        dry_run.work("example/shop")
    assert "would not be delivered" in caught.value.message


def test_work_dry_run_stops_on_a_full_disk(board: list[BoardIssue], monkeypatch: pytest.MonkeyPatch) -> None:
    """A disk too full stops the real start, so it stops the dry run, without cleaning."""
    board.append(_CLEAR)
    monkeypatch.setattr(service, "_loop_disk_pause_reason", lambda: "the disk is full")
    monkeypatch.setattr(service, "_loop_startup_cleanup", _must_not_write)
    assert dry_run.work("example/shop") == 1


def _must_not_write(*_args: object, **_kwargs: object) -> None:
    msg = "a dry run must not write"
    raise AssertionError(msg)


def _snapshot(root: pathlib.Path) -> dict[str, tuple[int, int]]:
    """Every file under ``root`` with its size and change time."""
    found: dict[str, tuple[int, int]] = {}
    for path in root.rglob("*"):
        if path.is_file():
            stat = path.stat()
            found[str(path)] = (stat.st_size, stat.st_mtime_ns)
    return found


def test_dry_runs_write_nothing(
    board: list[BoardIssue], monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Both folders, the log and the GitHub calls are the same before and after."""
    board.append(_CLEAR)
    calls: list[str] = []
    monkeypatch.setattr(service, "_fetch_open_issues", lambda repo: calls.append(repo) or [_CLEAR])
    for writer in ("_journal_trace_record", "_ensure_loop_labels", "_loop_startup_cleanup", "_run_delivery"):
        monkeypatch.setattr(service, writer, _must_not_write)
    # Both dev-org folders and the log hold something before the dry runs.
    for seeded in ("config/dev-org/settings.toml", "state/dev-org/trace.jsonl", "state/dev-org/dev-org.log"):
        (tmp_path / seeded).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / seeded).write_text("# seed\n", encoding="utf-8")
    before = _snapshot(tmp_path)
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 0
    assert cli.main(["work", "--dry-run"]) == 0
    assert _snapshot(tmp_path) == before
    # GitHub was only read: the board, and nothing else.
    assert calls
    assert set(calls) == {calls[0]}
