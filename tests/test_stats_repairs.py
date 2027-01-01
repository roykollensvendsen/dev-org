"""``dev-org stats --json`` says how many merged changes needed a repair (issue #4480)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.commands import stats
from dev_org.entries.commands.stats import stats_github, stats_repairs
from dev_org.foundation.state import forms
from dev_org.service import settings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest

NOW = datetime.now(UTC)
OLD = NOW - timedelta(days=10)
FRESH = NOW - timedelta(days=1)
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.com")


def _commit(repo: Path, text: str, at: datetime) -> str:
    """One commit that leaves ``a.py`` with ``text``; its name."""
    (repo / "a.py").write_text(text)
    env = {"GIT_COMMITTER_DATE": at.isoformat(), "GIT_AUTHOR_DATE": at.isoformat(), "PATH": "/usr/bin:/bin"}
    for args in (("add", "a.py"), ("commit", "-q", "-m", "step")):
        subprocess.run([*GIT, *args], cwd=repo, check=True, env=env)
    done = subprocess.run([*GIT, "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _row(number: int, title: str, at: datetime, sha: str, body: str = "") -> dict[str, object]:
    merged = at.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"number": number, "title": title, "body": body, "mergedAt": merged, "mergeCommit": {"oid": sha}}


def _history(repo: Path) -> stats_github.Rows:
    """Four merged pull requests: one a fix names, one whose line it rewrote, that fix, and a fresh one."""
    subprocess.run([*GIT, "init", "-q", "-b", "main"], cwd=repo, check=True)
    hour = timedelta(hours=1)
    first = _commit(repo, "first_value = 1\n", OLD)
    _commit(repo, "first_value = 1\nsecond_value = 2\n", OLD + hour)
    second = _commit(repo, "first_value = 1\nsecond_value = 2\nthird_value = 3\n", OLD + hour)
    third = _commit(repo, "first_value = 1\nsecond_value = 20\nthird_value = 3\n", OLD + 24 * hour)
    fresh = _commit(repo, "first_value = 1\nsecond_value = 20\nthird_value = 30\n", FRESH)
    says = "## Intent\nPR #1 was wrong.\n\n## The details\nPR #2 is only listed.\n\nCloses #30\n"
    return [
        _row(1, "feat: One", OLD, first),
        _row(2, "feat: Two", OLD + hour, second),
        _row(3, "fix: Right", OLD + 24 * hour, third, says),
        _row(4, "feat: Four", FRESH, fresh),
    ]


def _answering(rows: stats_github.Rows, asked: list[str]) -> Callable[[list[str]], stats_github.Rows]:
    def ask(args: list[str]) -> stats_github.Rows:
        day = args[args.index("--search") + 1].removeprefix("merged:")
        asked.append(day)
        return [row for row in rows if str(row["mergedAt"]).startswith(day)]

    return ask


def _print_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: stats_github.Rows, asked: list[str]
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(stats, "read_github", lambda _since, _now: ([], []))
    monkeypatch.setattr(stats_github, "_gh_list", _answering(rows, asked))
    monkeypatch.chdir(tmp_path)
    assert stats.stats(argparse.Namespace(window="24h", json=True)) == 0


def test_stats_json_gives_each_day_its_repairs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A settled day counts; a day too new says nothing instead of 0; a day's merges are asked for once."""
    asked: list[str] = []
    rows = _history(tmp_path)
    _print_json(tmp_path, monkeypatch, rows, asked)
    printed = json.loads(capsys.readouterr().out)["repairs"]
    assert printed["unread"] is None
    days = printed["days"]
    totals = {key: sum(day[key] or 0 for day in days) for key in ("merged", "repaired", "maybe_repaired")}
    assert totals == {"merged": 4, "repaired": 1, "maybe_repaired": 1}
    fresh = {"day": FRESH.date().isoformat(), "merged": 1}
    assert days[-1] == {**fresh, "repaired": None, "maybe_repaired": None, "too_new": 1}
    assert all(day["repaired"] is not None and day["too_new"] == 0 for day in days[:-1])

    assert len(asked) == stats_repairs.DAYS
    asked.clear()
    _print_json(tmp_path, monkeypatch, rows, asked)
    assert json.loads(capsys.readouterr().out)["repairs"] == printed
    assert not {str(day["day"]) for day in days} & set(asked)


def test_a_day_github_does_not_answer_for_gives_a_reason_and_no_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _print_json(tmp_path, monkeypatch, _history(tmp_path)[:-1], [])
    printed = json.loads(capsys.readouterr().out)["repairs"]
    day = FRESH.date().isoformat()
    assert printed == {"unread": f"GitHub named no merged pull request for {day}", "days": []}


def test_an_answer_nobody_asks_for_any_more_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(forms, "stats_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(stats_github, "_gh_list", lambda _args: [{"number": 1}])
    old = tmp_path / "merged-2026-01-01.json"
    old.write_text("{}")
    os.utime(old, (0, 0))
    assert stats_github.read_kept("merged-now", NOW, [], 300.0) == [{"number": 1}]
    assert [path.name for path in tmp_path.iterdir()] == ["merged-now.json"]


def test_a_folder_without_history_gives_a_reason_and_no_numbers(tmp_path: Path) -> None:
    assert stats_repairs.main_commits(tmp_path, OLD) == []
    found = stats_repairs.document([], [], NOW)
    assert found == {"unread": stats_repairs.NO_HISTORY, "days": []}


def test_a_pull_request_is_read_with_every_commit_since_the_one_before(tmp_path: Path) -> None:
    changes = [stats_repairs.change_of(row) for row in _history(tmp_path)]
    commits = stats_repairs.main_commits(tmp_path, OLD - timedelta(days=1))
    found = {change.number: change for change in stats_repairs.with_lines(changes, commits)}
    assert found[2].added == {("a.py", "second_value = 2"), ("a.py", "third_value = 3")}
    assert found[3].removed == {("a.py", "second_value = 2")}
    assert found[3].issues == {30}
    assert found[3].says.strip() == "PR #1 was wrong."


def test_changed_text_that_looks_like_a_diff_header_stays_text() -> None:
    header = "\x01abc 2026-12-01T00:30:00+01:00\n\ndiff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n"
    log = header + "--- a/y\n+++ b/z"
    (commit,) = stats_repairs.commits_in(log)
    assert commit.day == "2026-11-30"
    assert commit.removed == {("x", "-- a/y")}
    assert commit.added == {("x", "++ b/z")}
