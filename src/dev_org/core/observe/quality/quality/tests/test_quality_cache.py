"""Each commit's quality is measured once and kept (issue #1791)."""

from __future__ import annotations

import argparse
import json
import subprocess
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.commands import quality as command

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _checkout(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "src" / "dev_org").mkdir(parents=True)
    (repo / "src" / "dev_org" / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _git(repo.parent, "init", "-q", str(repo))
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one")
    return repo


def _doc(commit: str, at: str) -> dict[str, Any]:
    return {"schema": quality.SCHEMA, "commit": commit, "measured_at": at}


def test_a_measured_commit_is_read_back_not_measured_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _checkout(tmp_path)
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(repo)
    args = argparse.Namespace(json=True, record=False, history=False)
    assert command.quality_command(args) == 0
    first = json.loads(capsys.readouterr().out)
    head = _git(repo, "rev-parse", "HEAD")
    assert (command.documents_path() / f"{head}.json").is_file()
    assert command.documents_path().name == "quality"

    def no_measure(_checkout: Path) -> dict[str, Any]:
        message = "measured again"
        raise AssertionError(message)

    monkeypatch.setattr(command, "document", no_measure)
    assert command.quality_command(args) == 0
    assert json.loads(capsys.readouterr().out) == first
    # The printed document adds the trace's delivery counts, as the tab does (issue #2214),
    # and the system's delivery effect (issue #3742); neither is kept with the measurement.
    kept = {key: value for key, value in first.items() if key not in {"deliveries", "delivery_effect"}}
    assert quality.latest(repo) == kept


def test_latest_falls_back_to_the_newest_kept_commit(tmp_path: Path) -> None:
    repo = _checkout(tmp_path)
    folder = tmp_path / "kept"
    assert quality.latest(repo, folder) is None
    quality.keep_document(folder, _doc("old", "2026-12-01T00:00:00+00:00"))
    quality.keep_document(folder, _doc("newer", "2026-12-02T00:00:00+00:00"))
    fallback = quality.latest(repo, folder)
    assert fallback is not None
    assert fallback["commit"] == "newer"
    head = _git(repo, "rev-parse", "HEAD")
    quality.keep_document(folder, _doc(head, "2026-11-01T00:00:00+00:00"))
    own = quality.latest(repo, folder)
    assert own is not None
    assert own["commit"] == head
