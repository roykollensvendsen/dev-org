"""The end of a session reruns a leak's suspects alone, and only then (issue #5211)."""

from __future__ import annotations

from pathlib import Path

import leak_rerun
import live_state_writes
import pytest


@pytest.fixture(autouse=True)
def fresh_report(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test drives an empty report, and the session's own records come back after."""
    monkeypatch.delenv(leak_rerun.RERUN_ENV, raising=False)
    monkeypatch.setattr(live_state_writes, "_RECORDS", [])


class FakeRerun:
    """Stands in for the script: remembers each call and answers with ``writers``."""

    def __init__(self, writers: list[str]) -> None:
        self.writers = writers
        self.calls: list[tuple[Path, list[str], float]] = []

    def __call__(self, path: Path, tests: list[str], timeout: float) -> list[str]:
        self.calls.append((path, tests, timeout))
        return self.writers


def _leak(path: str = "/home/op/.config/x") -> None:
    live_state_writes.record_outside("changed", path, "t::a", suspects=("t::a", "t::b"))


def test_unpinned_change_is_rerun_with_its_suspects_limited_in_time() -> None:
    _leak()
    fake = FakeRerun(["t::b"])
    assert leak_rerun.rerun_unpinned(fake) == 1
    assert fake.calls == [(Path("/home/op/.config/x"), ["t::a", "t::b"], leak_rerun.TIMEOUT)]
    assert "written by t::b (found by rerun)" in live_state_writes.render()


def test_rerun_with_no_writer_keeps_the_suspects() -> None:
    _leak()
    leak_rerun.rerun_unpinned(FakeRerun([]))
    report = live_state_writes.render()
    assert "suspects: t::a, t::b" in report
    assert "rerun found no writer" in report


def test_session_without_such_change_starts_no_rerun() -> None:
    fake = FakeRerun(["t::b"])
    assert leak_rerun.rerun_unpinned(fake) == 0
    assert fake.calls == []


def test_known_writer_starts_no_rerun_and_report_is_unchanged() -> None:
    _leak()
    live_state_writes.name_known_writer("/home/op/.config/x", "t::a")
    before = live_state_writes.render()
    fake = FakeRerun(["t::b"])
    assert leak_rerun.rerun_unpinned(fake) == 0
    assert fake.calls == []
    assert live_state_writes.render() == before


def test_a_rerun_session_never_reruns_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _leak()
    monkeypatch.setenv(leak_rerun.RERUN_ENV, "1")
    fake = FakeRerun(["t::b"])
    assert leak_rerun.rerun_unpinned(fake) == 0
    assert fake.calls == []


def test_the_script_is_the_default_rerun() -> None:
    assert leak_rerun.script_rerun().__module__ == "rerun_suspects"
