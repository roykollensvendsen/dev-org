"""A dry run gives the verdict a real start would, and writes nothing (DEL-R34, issue #699)."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest

from dev_org import cli_shell, hub_facts, service
from dev_org.commands import deliver, dry_run, work
from dev_org.core import hub_checks

if TYPE_CHECKING:
    from pathlib import Path


def _issue(number: str, *, ready: bool = True) -> service.BoardIssue:
    return service.BoardIssue(
        external_id=number,
        title=f"Issue {number}",
        labels=frozenset({"type:slice"} if ready else set()),
        body="",
    )


def _snapshot(*folders: Path) -> dict[str, bytes]:
    return {
        str(path): path.read_bytes()
        for folder in folders
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _refused(reason: str) -> None:
    message = f"#14 was refused: {reason}"
    raise cli_shell.wrong_state(message, why="the checks of DEL-R33 must pass", next_step="dev-org show 14")


def test_deliver_dry_run_gives_the_real_verdict_framed_as_would_be(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: same check, reason, next step and exit code; only the frame differs."""
    monkeypatch.setattr(service, "_guard_deliverable", lambda *_a, **_k: _refused("it depends on #12"))
    args = argparse.Namespace(issue="14", repo="o/r", dry_run=False, engine="claude-code")
    with pytest.raises(cli_shell.CliError) as real:
        deliver.deliver(args)
    args.dry_run = True
    with pytest.raises(cli_shell.CliError) as dry:
        deliver.deliver(args)
    assert real.value.message == "#14 was refused: it depends on #12"
    assert dry.value.message == "#14 would be refused: it depends on #12"
    assert (dry.value.why, dry.value.next, dry.value.exit, dry.value.code) == (
        real.value.why,
        real.value.next,
        real.value.exit,
        real.value.code,
    )
    assert capsys.readouterr().out.strip().splitlines()[-1] == hub_checks.NOTHING_STARTED


def test_a_dry_run_makes_the_hub_checks_a_real_start_makes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 1: a hub that lacks a check refuses the dry run as it refuses the attempt."""
    monkeypatch.setattr(service, "_guard_deliverable", lambda *_a, **_k: None)
    lacking = service.DeliveryRefusedError(
        error="GH-14 was not delivered: the hub lacks git",
        why="git: git is not installed",
        next="install git",
    )
    monkeypatch.setattr(hub_facts, "refused_attempt", lambda *_a, **_k: lacking)
    refusal = dry_run.start_verdict(14, repo="o/r", engine="opencode")
    assert refusal is not None
    assert refusal.message == "GH-14 would not be delivered: the hub lacks git"
    assert refusal.why == "git: git is not installed"
    assert refusal.exit == cli_shell.Exit.FAILED


def test_work_dry_run_refuses_the_pick_a_real_start_would_refuse(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: work names no issue the loop would refuse seconds later."""
    monkeypatch.setattr(service, "_work_dry_run", lambda *_a, **_k: 0)
    monkeypatch.setattr(service, "_fetch_open_issues", lambda *_a, **_k: [_issue("14")])
    monkeypatch.setattr(dry_run, "pick", lambda issues: issues[0])
    monkeypatch.setattr(service, "_guard_deliverable", lambda *_a, **_k: _refused("it depends on #12"))
    args = argparse.Namespace(repo="o/r", dry_run=True, engine="opencode")
    with pytest.raises(cli_shell.CliError) as dry:
        work.work(args)
    assert dry.value.message == "#14 would be refused: it depends on #12"
    assert dry.value.exit == cli_shell.Exit.FAILED
    assert capsys.readouterr().out.strip().splitlines()[-1] == hub_checks.NOTHING_STARTED


def test_a_dry_run_writes_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Criterion 2: both dev-org folders, the log and the GitHub calls are unchanged."""
    state, config = tmp_path / "state", tmp_path / "config"
    for folder in (state, config):
        folder.mkdir()
        (folder / "follow.jsonl").write_text('{"event_type": "loop.picked"}\n', encoding="utf-8")
    calls: list[tuple[str, str]] = []

    def board(repo: str) -> list[service.BoardIssue]:
        calls.append(("GET", repo))
        return [_issue("14")]

    def journal_write(*_args: object, **_kwargs: object) -> None:
        calls.append(("WRITE", "log"))

    monkeypatch.setattr(service, "_fetch_open_issues", board)
    monkeypatch.setattr(service, "wait_reasons", lambda *_a, **_k: ["it depends on #12, which is still open"])
    monkeypatch.setattr(service, "_journal_loop_failed", journal_write)
    before = _snapshot(state, config)
    refusal = dry_run.start_verdict(14, repo="o/r", engine="opencode")
    assert refusal is not None
    assert refusal.message == "#14 would be refused: it depends on #12, which is still open"
    assert _snapshot(state, config) == before
    assert all(method == "GET" for method, _ in calls)

    lacking = hub_checks.HubFacts(
        git_installed=False,
        app_id_set=True,
        pem_present=True,
        keys_file="keys.env",
        pem_file="app.pem",
        model="m",
        key_name=None,
        key_reason=None,
        checks_command="make check",
        settings_file="settings.toml",
    )
    monkeypatch.setattr(service, "wait_reasons", lambda *_a, **_k: [])
    monkeypatch.setattr(hub_facts, "read", lambda: lacking)
    refusal = dry_run.start_verdict(14, repo="o/r", engine="opencode")
    assert refusal is not None
    assert "would not be delivered" in refusal.message
    assert _snapshot(state, config) == before
    assert all(method == "GET" for method, _ in calls)
