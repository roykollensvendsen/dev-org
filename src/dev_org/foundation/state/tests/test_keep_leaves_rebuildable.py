"""A folder moved aside keeps its work and leaves out what uv rebuilds (issue #5257).

On 27 December the keep tree filled the laptop's disk: each kept delivery
folder was about 680 MB, and 600 MB of it was ``.venv`` and tool caches
that a fresh ``uv sync`` or check run rebuilds. These tests pin that a
move aside keeps every file of work and drops only those folders, and
that the trace record names what was left out and its size.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop import keep
from dev_org.entries.commands.doctor import checks
from dev_org.foundation.state import generations

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: A fixed day, so the kept folder's place is known.
_DAY = datetime(2026, 12, 27, 18, 48, tzinfo=UTC)

#: The doctor's kept-folders note, read by name as ``tests/test_doctor.py`` reads each check.
_KEPT_NOTE = "_kept_note"


def _delivery_folder(state: Path) -> Path:
    """A delivery folder holding a file of work and every rebuilt folder, 10 bytes each."""
    folder = state / "work" / "5257-delivery"
    (folder / "src" / "pkg").mkdir(parents=True)
    (folder / "src" / "pkg" / "work.py").write_text("print(1)\n", encoding="utf-8")
    (folder / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    for name in (".venv", ".mypy_cache", ".ruff_cache", ".pytest_cache"):
        (folder / name).mkdir()
        (folder / name / "blob").write_bytes(b"x" * 10)
    (folder / "src" / "pkg" / "__pycache__").mkdir()
    (folder / "src" / "pkg" / "__pycache__" / "work.pyc").write_bytes(b"x" * 10)
    return folder


def test_move_aside_keeps_the_work_and_leaves_out_the_rebuilt_folders(tmp_path: Path) -> None:
    """The work file and the git link are kept; every rebuilt folder is gone."""
    folder = _delivery_folder(tmp_path)
    kept = keep.move_folder_aside(folder, tmp_path, _DAY)
    assert not folder.exists()
    assert (kept / "src" / "pkg" / "work.py").read_text(encoding="utf-8") == "print(1)\n"
    assert (kept / ".git").is_file()
    left = [p for p in kept.rglob("*") if p.name in keep.REBUILT_NAMES]
    assert left == []


def test_guarded_removal_trace_names_what_was_left_out_and_its_size(tmp_path: Path) -> None:
    """The one trace event of a guarded removal names each rebuilt folder and the bytes."""
    folder = _delivery_folder(tmp_path)
    events: list[dict[str, object]] = []
    keep.guarded_folder_removal(folder, tmp_path, emit=events.append, when=_DAY, now=_DAY)
    (event,) = events
    payload = event["payload"]
    assert isinstance(payload, dict)
    names = (".mypy_cache", ".pytest_cache", ".ruff_cache", ".venv", "__pycache__")
    assert payload["left_out"] == dict.fromkeys(names, 10)
    assert payload["left_out_bytes"] == 50


def test_a_link_named_like_a_rebuilt_folder_is_dropped_without_touching_its_target(tmp_path: Path) -> None:
    """A ``.venv`` that is a link is unlinked; the folder it points to is never removed."""
    outside = tmp_path / "shared-venv"
    outside.mkdir()
    (outside / "keepme").write_text("x", encoding="utf-8")
    folder = tmp_path / "work" / "linked"
    folder.mkdir(parents=True)
    (folder / ".venv").symlink_to(outside)
    aside = keep.set_aside(folder, tmp_path, _DAY)
    assert not (aside.kept / ".venv").exists()
    assert (outside / "keepme").is_file()
    assert aside.left_out == {".venv": 0}


def _kept_days(state: Path, sizes: dict[str, int]) -> None:
    """One kept folder on each named day, holding a file of the given size."""
    for day, size in sizes.items():
        kept = state / "keep" / day / f"delivery-{day}"
        kept.mkdir(parents=True)
        (kept / "work").write_bytes(b"x" * size)


def _usage(free: int) -> object:
    """A stand-in for ``shutil.disk_usage`` reporting ``free`` bytes free."""
    return type("Usage", (), {"free": free, "total": free * 10, "used": 0})()


def test_doctor_warns_when_kept_folders_pass_a_quarter_of_the_free_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 25 % of the free disk, the kept row warns and names the largest days first."""
    _kept_days(tmp_path, {"20261225": 100, "20261226": 300, "20261227": 200})
    monkeypatch.setattr(generations, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: _usage(2000))
    row = getattr(checks, _KEPT_NOTE)()
    assert row is not None
    assert row.found.startswith(
        "warning: the kept folders take 600 B, more than 25% of the 2.0 KiB still free"
    )
    assert "largest days are 20261226 (300 B), 20261227 (200 B), 20261225 (100 B)" in row.found


def test_doctor_does_not_warn_while_kept_folders_are_small_against_the_free_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under the share, the kept row reads as before, with no warning."""
    _kept_days(tmp_path, {"20261227": 100})
    monkeypatch.setattr(generations, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: _usage(10_000))
    row = getattr(checks, _KEPT_NOTE)()
    assert row is not None
    assert "warning" not in row.found
