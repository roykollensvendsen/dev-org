"""The changes only the folder snapshot saw are kept across runs (DEL-R38, issue #5235).

The proofs use a throwaway copy of a live folder and a throwaway pytest cache,
never the operator's real folders.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import live_state_writes
import pytest
import snapshot_history

if TYPE_CHECKING:
    from collections.abc import Iterator

TODAY = date(2026, 12, 28)


class _Cache:
    """A stand-in for pytest's cache whose folders lie in a throwaway place."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def mkdir(self, name: str) -> Path:
        folder = self.root / "d" / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder


@pytest.fixture(autouse=True)
def _the_proof_does_not_leak_into_the_suite_s_report() -> Iterator[None]:
    """Start and end each proof on empty records, so the suite's report stays clean."""
    live_state_writes.begin_session()
    yield
    live_state_writes.begin_session()


def _shell_child_writes_a_guarded_folder(state: Path, test: str) -> None:
    """Let a shell child of ``test`` write into ``state``, and let the folder guard find it."""
    before = guard.snapshot((str(state),))
    env = {**os.environ, guard.CHILD_TEST_ENV: test}
    target = str(state / "loop-stop")
    subprocess.run(["/bin/sh", "-c", 'printf stop > "$1"', "sh", target], env=env, check=True)
    after = guard.snapshot((str(state),))
    guard.report_changes(test, before, after, (test,), guard.live_child_tests())


def test_a_shell_child_write_is_kept_and_counted(tmp_path: Path, request: pytest.FixtureRequest) -> None:
    """A shell child's write is kept as one JSON line in the cache, and the report counts it."""
    test = request.node.nodeid
    state = tmp_path / "state"
    state.mkdir()
    cache = _Cache(tmp_path / "cache")
    _shell_child_writes_a_guarded_folder(state, test)

    line = snapshot_history.kept_report(cache, tmp_path, TODAY)  # type: ignore[arg-type]

    kept = cache.mkdir(snapshot_history.CACHE_FOLDER) / snapshot_history.FILENAME
    entries = [json.loads(text) for text in kept.read_text(encoding="utf-8").splitlines()]
    assert len(entries) == 1
    assert entries[0]["path"] == str(state / "loop-stop")
    assert entries[0]["date"] == TODAY.isoformat()
    assert test in entries[0]["suspects"]
    assert line == f"{snapshot_history.KEPT_LINE}1, newest: {state / 'loop-stop'}"


def test_each_kept_change_is_one_json_line_with_path_suspects_and_date(tmp_path: Path) -> None:
    """Two changes in one session become two lines, appended to what an earlier run kept."""
    file = tmp_path / snapshot_history.FILENAME
    file.write_text(
        json.dumps({"path": "/old", "suspects": [], "date": "2026-12-20"}) + "\n", encoding="utf-8"
    )
    live_state_writes.record_outside("created", "/a", "t.py::one")
    live_state_writes.record_outside("changed", "/b", None, suspects=("t.py::two", "t.py::three"))

    snapshot_history.keep(file, live_state_writes.snapshot_only(), TODAY)

    lines = [json.loads(text) for text in file.read_text(encoding="utf-8").splitlines()]
    assert [entry["path"] for entry in lines] == ["/old", "/a", "/b"]
    assert lines[2] == {"path": "/b", "suspects": ["t.py::three", "t.py::two"], "date": "2026-12-28"}


def test_the_report_counts_only_the_last_30_days(tmp_path: Path) -> None:
    """A change older than 30 days is left out of the count; the newest path is named."""
    file = tmp_path / snapshot_history.FILENAME
    days = ["2026-11-01", "2026-12-01", "2026-12-27"]
    text = "".join(
        json.dumps({"path": f"/p{n}", "suspects": [], "date": d}) + "\n" for n, d in enumerate(days)
    )
    file.write_text(text + "not json\n", encoding="utf-8")

    assert snapshot_history.count_line(file, TODAY) == f"{snapshot_history.KEPT_LINE}2, newest: /p2"


def test_a_quiet_month_says_none_in_30_days(tmp_path: Path) -> None:
    """With no change kept in the last 30 days, the report says so."""
    file = tmp_path / snapshot_history.FILENAME
    file.write_text(json.dumps({"path": "/p", "suspects": [], "date": "2026-10-01"}) + "\n", encoding="utf-8")

    assert snapshot_history.count_line(file, TODAY) == f"{snapshot_history.KEPT_LINE}none in 30 days"
    assert snapshot_history.count_line(tmp_path / "missing", TODAY).endswith("none in 30 days")


def test_the_kept_file_never_lies_in_the_operators_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cache that lies in a live dev-org folder, outside the suite's checkout, keeps nothing."""
    live = os.path.realpath(tmp_path / "state")
    monkeypatch.setattr(snapshot_history, "live_folders", lambda: (live,))
    checkout = tmp_path / "checkout"
    cache = _Cache(tmp_path / "state" / "cache")

    assert snapshot_history.kept_file(cache, checkout) is None  # type: ignore[arg-type]
    assert snapshot_history.kept_file(_Cache(tmp_path / "elsewhere"), checkout) is not None  # type: ignore[arg-type]


def test_a_run_without_the_cache_says_nothing_is_kept() -> None:
    """With pytest's cache switched off, nothing is written and the report says why."""
    assert snapshot_history.kept_file(None, Path("/suite")) is None
    assert snapshot_history.kept_report(None, Path("/suite")).endswith("pytest's cache folder is off")


def test_the_kept_file_lies_in_pytests_own_cache_folder(request: pytest.FixtureRequest) -> None:
    """The running session's pytest cache gives the kept file, inside its cache folder.

    A run with pytest's cache switched off (``-p no:cacheprovider``, as the
    run of each changed file alone does) has no cache to look in.
    """
    cache = getattr(request.config, "cache", None)
    if cache is None:
        pytest.skip("pytest's cache folder is switched off in this run")
    file = snapshot_history.kept_file(cache, request.config.rootpath)

    assert file is not None
    assert file.parent == cache.mkdir(snapshot_history.CACHE_FOLDER)
    assert file.name == snapshot_history.FILENAME
