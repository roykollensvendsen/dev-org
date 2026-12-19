"""A dry run gives the verdict a real start would give, and writes nothing (DEL-R34)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org import cli, hub_facts, service
from dev_org.core import hub_checks
from dev_org.core.board import BoardIssue

if TYPE_CHECKING:
    import pathlib


def _facts(*, app_id_set: bool = True) -> hub_checks.HubFacts:
    return hub_checks.HubFacts(
        git_installed=True,
        app_id_set=app_id_set,
        pem_present=True,
        keys_file="keys.env",
        pem_file="dev-org-app.pem",
        model="engy/model",
        key_name=None,
        key_reason=None,
        checks_command="uv run pytest",
        settings_file="settings.toml",
    )


def _issue(number: str, *, labels: frozenset[str]) -> BoardIssue:
    body = "## Why\n\nAn email should show the date.\n\n## Expected files\n\n- shop/templates/order.html\n"
    return BoardIssue(external_id=number, title=f"issue {number}", labels=labels, body=body)


CLEAR = frozenset({"ready", "type:delivery", "prio:1"})
NOT_READY = frozenset({"type:delivery", "prio:1"})


def _tree(root: pathlib.Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def board(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> list[str]:
    """A fresh home, a fake board that records its calls, and no journal writes."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "config" / "dev-org").mkdir(parents=True)
    (tmp_path / "state" / "dev-org").mkdir(parents=True)
    (tmp_path / "config" / "dev-org" / "keys.env").write_text("GITHUB_APP_ID=1\n")
    calls: list[str] = []
    issues = [_issue("17", labels=CLEAR), _issue("18", labels=NOT_READY)]

    def fetch(repo: str) -> list[BoardIssue]:
        calls.append(f"read {repo}")
        return issues

    def no_write(*_args: object, **_kwargs: object) -> None:
        msg = "a dry run must write nothing"
        raise AssertionError(msg)

    monkeypatch.setattr(service, "_fetch_open_issues", fetch)
    monkeypatch.setattr(service, "_journal_trace_record", no_write)
    monkeypatch.setattr(service, "_journal_loop_failed", no_write)
    monkeypatch.setattr(service, "_ensure_loop_labels", no_write)
    monkeypatch.setattr(hub_facts, "read", _facts)
    return calls


@pytest.mark.usefixtures("board")
def test_deliver_dry_run_refuses_with_the_real_reason_and_code(capsys: pytest.CaptureFixture[str]) -> None:
    """The issue checks of a real start refuse a not-ready issue, framed as would."""
    assert cli.main(["deliver", "--issue", "18", "--dry-run"]) == 1
    dry = capsys.readouterr().err
    assert cli.main(["deliver", "--issue", "18"]) == 1
    real = capsys.readouterr().err
    assert "#18 was refused: it is not labelled ready" in real
    assert real.replace("was refused", "would be refused") == dry
    assert "#18 would be refused: it is not labelled ready" in dry


@pytest.mark.usefixtures("board")
def test_deliver_dry_run_makes_the_hub_checks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hub without its GitHub identity refuses the dry run like the real start."""
    monkeypatch.setattr(hub_facts, "read", lambda: _facts(app_id_set=False))
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 1
    out = capsys.readouterr().out
    assert "GH-17 would be refused: identity: GITHUB_APP_ID is missing" in out


def test_deliver_dry_run_names_a_clear_issue(board: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """A clear issue on a whole hub is the one the dry run would deliver."""
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 0
    assert "would deliver GH-17" in capsys.readouterr().out
    assert board == ["read roykollensvendsen/dev-org"]


@pytest.mark.usefixtures("board")
def test_work_dry_run_makes_the_hub_checks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The loop's dry run refuses on a hub that lacks a check a real start makes."""
    monkeypatch.setattr(hub_facts, "read", lambda: _facts(app_id_set=False))
    assert cli.main(["work", "--dry-run"]) == 1
    assert "would be refused: identity" in capsys.readouterr().out


def test_a_dry_run_writes_nothing(board: list[str], tmp_path: pathlib.Path) -> None:
    """Both dev-org folders, the log and GitHub see only reads across every dry run."""
    before = _tree(tmp_path)
    assert cli.main(["deliver", "--issue", "17", "--dry-run"]) == 0
    assert cli.main(["work", "--dry-run"]) == 0
    assert cli.main(["deliver", "--issue", "18", "--dry-run"]) == 1
    assert _tree(tmp_path) == before
    assert board
    assert all(call.startswith("read ") for call in board)
