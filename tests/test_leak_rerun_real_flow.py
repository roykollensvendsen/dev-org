"""The folder guard's session end reruns a leak's suspects with the real script (issue #5211).

These tests drive the guard's own ``pytest_sessionfinish`` hook, the place the
suite runs it, and once the real ``scripts/rerun_suspects.py`` on two small
suspect tests, so the rerun is proven in the flow and not only through a fake.
"""

from __future__ import annotations

import textwrap
from pathlib import Path
from types import SimpleNamespace

import _live_folders_guard as guard
import leak_rerun
import live_state_writes
import pytest

_PATH = "/stand-in/operator-state/leak"

#: Two suspect tests: the first writes its own home into the target through a shell, the second leaves it alone.
_SUSPECTS = textwrap.dedent(
    """
    import os
    import subprocess

    def test_writes():
        target = os.environ["RERUN_TARGET"]
        subprocess.run(["sh", "-c", f"echo \\"$HOME\\" > '{target}'"], check=True)

    def test_quiet():
        pass
    """
)


@pytest.fixture(autouse=True)
def fresh_report(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test drives an empty report outside any rerun, and the session's own records come back after."""
    monkeypatch.delenv(leak_rerun.RERUN_ENV, raising=False)
    monkeypatch.setattr(live_state_writes, "_RECORDS", [])
    monkeypatch.setattr(live_state_writes, "_WORKER_UNEXPLAINED", [])


def _worker_session() -> tuple[SimpleNamespace, dict[str, object]]:
    """A stand-in for a parallel worker's session, and the output it hands its controller."""
    output: dict[str, object] = {}
    return SimpleNamespace(config=SimpleNamespace(workeroutput=output)), output


def _answer(writers: list[str], calls: list[list[str]]) -> leak_rerun.Rerun:
    """A stand-in script that notes the suspects it was given and answers ``writers``."""

    def rerun(_path: Path, tests: list[str], _timeout: float) -> list[str]:
        calls.append(tests)
        return writers

    return rerun


def _end_session(monkeypatch: pytest.MonkeyPatch, writers: list[str]) -> tuple[list[list[str]], object]:
    """Run the guard's session end with a stand-in script; give its calls and the handed-on count."""
    calls: list[list[str]] = []
    monkeypatch.setattr(leak_rerun, "script_rerun", lambda: _answer(writers, calls))
    session, output = _worker_session()
    guard.pytest_sessionfinish(session)  # type: ignore[arg-type]
    return calls, output[live_state_writes.UNEXPLAINED_PROPERTY]


def test_the_guard_s_session_end_reruns_and_counts_a_found_writer_as_explained(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_state_writes.record_outside("changed", _PATH, "t::a", suspects=("t::a", "t::b"))
    calls, count = _end_session(monkeypatch, ["t::b"])
    assert calls == [["t::a", "t::b"]]
    assert count == 0
    assert "written by t::b (found by rerun)" in live_state_writes.render()


def test_the_guard_s_session_end_keeps_the_suspects_when_no_rerun_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_state_writes.record_outside("changed", _PATH, "t::a", suspects=("t::a", "t::b"))
    calls, count = _end_session(monkeypatch, [])
    report = live_state_writes.render()
    assert calls == [["t::a", "t::b"]]
    assert count == 1
    assert "suspects: t::a, t::b; not narrowed: rerun found no writer" in report


def test_the_guard_s_session_end_starts_no_rerun_for_a_known_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    live_state_writes.record_outside("changed", _PATH, "t::a", suspects=("t::a", "t::b"))
    live_state_writes.name_known_writer(_PATH, "t::a")
    before = live_state_writes.render()
    calls, _count = _end_session(monkeypatch, ["t::b"])
    assert calls == []
    assert live_state_writes.render() == before


def test_the_script_marks_its_rerun_so_the_rerun_never_reruns_again(tmp_path: Path) -> None:
    rerun_suspects = leak_rerun.script_module()
    env = rerun_suspects.throwaway_env(tmp_path)
    assert env[leak_rerun.RERUN_ENV] == "1"


def test_the_real_script_names_the_writer_from_a_throwaway_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (suite / "test_suspects.py").write_text(_SUSPECTS, encoding="utf-8")
    target = tmp_path / "target"
    monkeypatch.setenv("RERUN_TARGET", str(target))
    writer, quiet = f"{suite}/test_suspects.py::test_writes", f"{suite}/test_suspects.py::test_quiet"
    live_state_writes.record_outside("created", str(target), writer, suspects=(writer, quiet))
    assert leak_rerun.rerun_unpinned(timeout=60.0) == 1
    assert f"written by {writer} (found by rerun)" in live_state_writes.render()
    home = target.read_text(encoding="utf-8").strip()
    assert home != str(Path.home())
    assert "rerun-suspect-" in home
