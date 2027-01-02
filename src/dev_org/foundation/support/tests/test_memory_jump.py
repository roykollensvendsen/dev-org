"""A loop step that makes memory jump is named in the trace (issue #6812)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.support import memory_jump

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_a_step_that_allocates_writes_a_memory_jump(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stand-in step that really allocates is named with its rise; the bar is lowered to keep the test light."""
    monkeypatch.setattr(memory_jump, "JUMP_MB", 50.0)
    events: list[tuple[str, dict[str, object]]] = []
    kept: list[bytes] = []

    def allocating() -> int:
        kept.append(b"x" * (120 * 1024 * 1024))  # every page written, so it counts as resident
        return len(kept)

    assert (
        memory_jump.watched("stand_in", allocating, lambda kind, payload: events.append((kind, payload)))()
        == 1
    )
    jumps = [payload for kind, payload in events if kind == "loop.memory_jump"]
    assert [jump["step"] for jump in jumps] == ["stand_in"]
    assert float(str(jumps[0]["rise_mb"])) > 50.0


def test_a_quiet_step_writes_only_its_two_numbers() -> None:
    """A step that raises memory by less than the bar writes no jump; its fields still hold both numbers."""
    events: list[tuple[str, dict[str, object]]] = []
    fields = memory_jump.after_step(
        "look", 1000.0, lambda kind, payload: events.append((kind, payload)), lambda: 1400.0
    )
    assert fields == {"rss_mb_before": 1000.0, "rss_mb_after": 1400.0}
    assert events == []


def test_a_rise_over_500_mb_is_named_with_its_size() -> None:
    """1.4 GB to 3.5 GB, the night of 02.01, names the step and a rise of 2100 MB."""
    events: list[tuple[str, dict[str, object]]] = []
    memory_jump.after_step(
        "merge_pass", 1400.0, lambda kind, payload: events.append((kind, payload)), lambda: 3500.0
    )
    assert events == [
        (
            "loop.memory_jump",
            {"step": "merge_pass", "rise_mb": 2100.0, "rss_mb_before": 1400.0, "rss_mb_after": 3500.0},
        )
    ]


def test_memory_is_read_from_the_status_file(tmp_path: Path) -> None:
    """The resident size in kilobytes becomes megabytes; an unreadable file still gives a number or None."""
    status = tmp_path / "status"
    status.write_text("Name:\tpython\nVmRSS:\t  2097152 kB\n", encoding="ascii")
    assert memory_jump.rss_mb(status) == 2048.0
    missing = memory_jump.rss_mb(tmp_path / "missing")
    assert missing is None or missing > 0
