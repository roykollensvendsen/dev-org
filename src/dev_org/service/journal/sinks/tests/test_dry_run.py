"""A dry run gives the verdict a real start would, and writes nothing (DEL-R34)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.model.board.board import BoardIssue
from dev_org.model.machines import hub_checks
from dev_org.service.hosts import board_wiring, hub_facts
from dev_org.service.journal.sinks import loop_journal
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pathlib


def _facts(*, identity: bool = True) -> hub_checks.HubFacts:
    """A hub that holds everything, or that lacks its GitHub identity."""
    return hub_checks.HubFacts(
        git_installed=True,
        app_id_set=identity,
        pem_present=identity,
        keys_file="keys.env",
        pem_file="dev-org-app.pem",
        model="engy/model",
        key_name=None,
        key_reason=None,
        checks_command="make check",
        settings_file="settings.toml",
    )


def _clear() -> BoardIssue:
    return BoardIssue(
        external_id="17",
        title="The order confirmation shows the delivery date",
        labels=frozenset({"ready", "type:delivery", "prio:1"}),
        body="## Why\n\nAn email should show the date.\n\n## Expected files\n\n- shop/order.html\n",
    )


def _not_ready() -> BoardIssue:
    return BoardIssue(
        external_id="17",
        title="One title",
        labels=frozenset({"type:delivery"}),
        body="## Expected files\n\n- shop/order.html\n",
    )


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> dict[str, list[object]]:
    """Fresh dev-org folders, a fake board, and a record of every write and GitHub call."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "config" / "dev-org").mkdir(parents=True)
    (tmp_path / "state" / "dev-org").mkdir(parents=True)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path / "config" / "dev-org")
    seen: dict[str, list[object]] = {"github": [], "journal": [], "board": [_clear()]}

    def fetch(repo: str) -> list[BoardIssue]:
        seen["github"].append(("read open issues", repo))
        return list(seen["board"])  # type: ignore[arg-type]

    def labels(repo: str) -> None:
        seen["github"].append(("create labels", repo))

    monkeypatch.setattr(board_wiring, "fetch_open_issues", fetch)
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", labels)
    monkeypatch.setattr(loop_journal, "journal_trace_record", seen["journal"].append)
    monkeypatch.setattr(hub_facts, "read", _facts)
    return seen


def _snapshot(root: pathlib.Path) -> dict[str, bytes]:
    """Every file under the two dev-org folders and the home, with its bytes."""
    return {
        str(path): path.read_bytes()
        for top in ("config", "state", "home")
        for path in (root / top).rglob("*")
        if path.is_file()
    }


def test_deliver_dry_run_gives_the_real_refusal_framed_would_be(
    hub: dict[str, list[object]], capsys: pytest.CaptureFixture[str]
) -> None:
    """The same verdict, reason and exit code as the real deliver, framed ``would be refused``."""
    hub["board"] = [_not_ready()]
    real = cli.main(["deliver", "--issue", "17"])
    real_err = capsys.readouterr().err
    dry = cli.main(["deliver", "--issue", "17", "--dry-run"])
    captured = capsys.readouterr()
    assert dry == real == 1
    assert "#17 was refused: " in real_err
    assert real_err.replace("was refused", "would be refused") == captured.err
    assert captured.out.strip().splitlines()[-1] == hub_checks.NOTHING_STARTED


def test_deliver_dry_run_refuses_a_hub_that_lacks_its_identity(
    hub: dict[str, list[object]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hub checks a real start makes are made too, and refuse the same way."""
    monkeypatch.setattr(hub_facts, "read", lambda: _facts(identity=False))
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 1
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0] == "dev-org deliver: GH-17 would be refused: the hub lacks identity"
    assert lines[-1] == hub_checks.NOTHING_STARTED
    assert hub["journal"] == []


@pytest.mark.usefixtures("hub")
def test_deliver_dry_run_names_a_clear_issue(capsys: pytest.CaptureFixture[str]) -> None:
    """A clear issue on a whole hub would be delivered, and nothing was started."""
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].startswith("dev-org deliver: would deliver GH-17 on ")
    assert lines[-1] == hub_checks.NOTHING_STARTED


@pytest.mark.usefixtures("hub")
def test_work_dry_run_refuses_a_hub_that_lacks_its_identity(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``work --dry-run`` makes the hub checks too, not only the board's pick."""
    monkeypatch.setattr(hub_facts, "read", lambda: _facts(identity=False))
    assert cli.main(["work", "--dry-run"]) == 1
    out = capsys.readouterr().out
    assert "would be refused: the hub lacks identity" in out
    assert out.strip().splitlines()[-1] == hub_checks.NOTHING_STARTED


@pytest.mark.parametrize(
    "command",
    [
        ["deliver", "--issue", "17", "--dry-run"],
        ["work", "--dry-run"],
    ],
)
@pytest.mark.parametrize("board", ["clear", "not ready", "no identity"])
def test_a_dry_run_writes_nothing(
    hub: dict[str, list[object]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    command: list[str],
    board: str,
) -> None:
    """The dev-org folders, the log and GitHub are as they were: only the board is read."""
    if board == "not ready":
        hub["board"] = [_not_ready()]
    if board == "no identity":
        monkeypatch.setattr(hub_facts, "read", lambda: _facts(identity=False))
    before = _snapshot(tmp_path)
    cli.main(command)
    assert _snapshot(tmp_path) == before
    assert hub["journal"] == []
    assert all(call[0] == "read open issues" for call in hub["github"])  # type: ignore[index]
