"""A dry run gives the verdict a real start would give, and writes nothing (DEL-R34)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli, hub_facts, service
from dev_org.core import hub_checks
from dev_org.core.board import BoardIssue

if TYPE_CHECKING:
    import pathlib

    import pytest


def _facts(*, app_id_set: bool = True) -> hub_checks.HubFacts:
    """A hub that holds everything, or lacks its GitHub id."""
    return hub_checks.HubFacts(
        git_installed=True,
        app_id_set=app_id_set,
        pem_present=True,
        keys_file="keys.env",
        pem_file="dev-org-app.pem",
        model="engy/model",
        key_name=None,
        key_reason=None,
        checks_command="make check",
        settings_file="settings.toml",
    )


def _issue(number: str, *, ready: bool = True, title: str = "The order page shows the date") -> BoardIssue:
    labels = {"type:delivery", "prio:1"} | ({"ready"} if ready else set())
    return BoardIssue(
        external_id=number,
        title=title,
        labels=frozenset(labels),
        body="## Why\n\nAn email should show the date.\n\n## Expected files\n\n- shop/order.html\n",
    )


def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, board: list[BoardIssue]) -> list[str]:
    """Fresh dev-org folders, a fake board, and a record of every GitHub call."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "config" / "dev-org").mkdir(parents=True)
    (tmp_path / "state" / "dev-org").mkdir(parents=True)
    (tmp_path / "config" / "dev-org" / "follow.jsonl").write_text("", encoding="utf-8")
    calls: list[str] = []

    def fetch(repo: str) -> list[BoardIssue]:
        calls.append(f"read board {repo}")
        return board

    def no_write(*_args: object, **_kwargs: object) -> None:
        calls.append("write")

    monkeypatch.setattr(service, "_fetch_open_issues", fetch)
    monkeypatch.setattr(service, "_journal_trace_record", no_write)
    monkeypatch.setattr(service, "_ensure_loop_labels", no_write)
    monkeypatch.setattr(service, "_loop_disk_pause_reason", lambda: None)
    return calls


def _snapshot(root: pathlib.Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def test_deliver_dry_run_gives_the_real_refusal_framed_would(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An issue the real deliver refuses is refused by the dry run, same reason and exit."""
    _isolate(monkeypatch, tmp_path, [_issue("14", ready=False)])
    monkeypatch.setattr(hub_facts, "read", _facts)
    real = cli.main(["deliver", "--issue", "14"])
    real_out = capsys.readouterr()
    dry = cli.main(["deliver", "--issue", "14", "--dry-run"])
    dry_out = capsys.readouterr()
    assert real == dry == 1
    real_text = real_out.out + real_out.err
    dry_text = dry_out.out + dry_out.err
    assert "#14 was refused:" in real_text
    reason = real_text.split("#14 was refused:", 1)[1].splitlines()[0]
    assert f"#14 would be refused:{reason}" in dry_text
    assert "nothing was started" in dry_text


def test_deliver_on_an_unreadable_board_says_so_and_exits_three(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a GitHub login both starts answer plainly, never with a traceback."""
    _isolate(monkeypatch, tmp_path, [])

    def unreadable(_repo: str) -> list[BoardIssue]:
        message = "dev-org work: cannot read the board: please run:  gh auth login"
        raise service.DeliveryError(message)

    monkeypatch.setattr(service, "_fetch_open_issues", unreadable)
    real = cli.main(["deliver", "--issue", "14"])
    real_text = capsys.readouterr().err
    dry = cli.main(["deliver", "--issue", "14", "--dry-run"])
    dry_out = capsys.readouterr()
    assert real == dry == 3
    assert "error: GH-14 was refused: the board cannot be read here" in real_text
    assert "error: GH-14 would be refused: the board cannot be read here" in dry_out.err
    assert dry_out.out.strip() == "nothing was started"
    assert "Traceback" not in real_text + dry_out.err


def test_deliver_dry_run_refuses_a_hub_that_lacks_its_identity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hub checks a real start makes are made by the dry run too."""
    _isolate(monkeypatch, tmp_path, [_issue("17")])
    monkeypatch.setattr(hub_facts, "read", lambda: _facts(app_id_set=False))
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 1
    out = capsys.readouterr().out
    assert "GH-17 would be refused: identity: GITHUB_APP_ID is missing" in out
    assert out.rstrip().endswith("nothing was started")


def test_deliver_dry_run_names_a_clear_issue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A clear issue on a complete hub would be delivered: exit 0."""
    _isolate(monkeypatch, tmp_path, [_issue("17")])
    monkeypatch.setattr(hub_facts, "read", _facts)
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 0
    assert "would deliver GH-17" in capsys.readouterr().out


def test_work_dry_run_refuses_what_the_loop_would_refuse(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hub that lacks its identity stops the dry run as it stops the loop."""
    _isolate(monkeypatch, tmp_path, [_issue("17")])
    monkeypatch.setattr(hub_facts, "read", lambda: _facts(app_id_set=False))
    assert cli.main(["work", "--dry-run"]) == 1
    out = capsys.readouterr().out
    assert "would be refused: identity:" in out
    assert "would deliver" not in out


def test_work_dry_run_exits_one_when_nothing_is_clear(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real work exits 1 with no clear issue, so the dry run does too."""
    _isolate(monkeypatch, tmp_path, [_issue("14", ready=False)])
    monkeypatch.setattr(hub_facts, "read", _facts)
    assert cli.main(["work", "--dry-run"]) == 1
    assert "no clear eligible issue" in capsys.readouterr().out


def test_a_dry_run_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both dev-org folders, the log and the GitHub calls are unchanged by a dry run."""
    calls = _isolate(monkeypatch, tmp_path, [_issue("14", ready=False), _issue("17")])
    monkeypatch.setattr(hub_facts, "read", lambda: _facts(app_id_set=False))
    before = _snapshot(tmp_path)
    cli.main(["deliver", "--issue", "14", "--dry-run"])
    cli.main(["deliver", "--issue", "17", "--dry-run"])
    cli.main(["work", "--dry-run"])
    capsys.readouterr()
    assert _snapshot(tmp_path) == before
    assert all(call.startswith("read board") for call in calls)
