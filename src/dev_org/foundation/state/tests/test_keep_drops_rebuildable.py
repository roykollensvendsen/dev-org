"""A set-aside folder drops its rebuildable Python environment (issue #5541).

On 28 December the keep tree had grown to 24 GB, most of it ``.venv`` and
``.mypy_cache`` folders that a fresh sync rebuilds. These tests pin the three
promises of the issue: a folder set aside keeps its tracked and untracked
work but not those two folders, a folder without them is kept exactly as it
was, and ``dev-org doctor`` counts the smaller folder.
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
_DAY = datetime(2026, 12, 28, 20, 25, tzinfo=UTC)

#: The doctor's kept-folders note, read by name as ``tests/test_doctor.py`` reads each check.
_KEPT_NOTE = "_kept_note"

#: The work a delivery folder holds, by path, with its bytes.
_WORK = {
    "src/pkg/tracked.py": b"print('tracked')\n",
    "notes/untracked.txt": b"not yet committed\n",
    ".git": b"gitdir: elsewhere\n",
}


def _write_work(folder: Path) -> None:
    """Write every file of :data:`_WORK` under ``folder``."""
    for name, data in _WORK.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)


def _with_environment(folder: Path, size: int) -> None:
    """Give ``folder`` a ``.venv`` and a ``.mypy_cache``, ``size`` bytes each."""
    for name in (".venv", ".mypy_cache"):
        (folder / name / "lib").mkdir(parents=True)
        (folder / name / "lib" / "blob").write_bytes(b"x" * size)


def _files(folder: Path) -> dict[str, bytes]:
    """Every file under ``folder`` by its relative path, with its bytes."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_set_aside_keeps_the_work_and_drops_venv_and_mypy_cache(tmp_path: Path) -> None:
    """Tracked and untracked files survive the set-aside; the environment and cache do not."""
    folder = tmp_path / "work" / "5541-delivery"
    _write_work(folder)
    _with_environment(folder, 100)
    aside = keep.set_aside(folder, tmp_path, _DAY)
    assert not folder.exists()
    assert not (aside.kept / ".venv").exists()
    assert not (aside.kept / ".mypy_cache").exists()
    assert _files(aside.kept) == _WORK
    assert aside.left_out == {".venv": 100, ".mypy_cache": 100}


def test_a_folder_without_venv_is_set_aside_exactly_as_before(tmp_path: Path) -> None:
    """With nothing to drop, every file is kept and the trace names nothing left out."""
    folder = tmp_path / "work" / "5541-plain"
    _write_work(folder)
    events: list[dict[str, object]] = []
    kept = keep.guarded_folder_removal(folder, tmp_path, emit=events.append, when=_DAY, now=_DAY)
    assert kept == keep.kept_dir(tmp_path, _DAY) / "5541-plain"
    assert _files(kept) == _WORK
    (event,) = events
    payload = event["payload"]
    assert isinstance(payload, dict)
    assert "left_out" not in payload


def test_doctor_kept_total_excludes_the_dropped_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The doctor's kept row sizes the folder after its environment was dropped."""
    folder = tmp_path / "work" / "5541-delivery"
    _write_work(folder)
    _with_environment(folder, 5000)
    keep.set_aside(folder, tmp_path, _DAY)
    work_bytes = sum(len(data) for data in _WORK.values())
    assert keep.total_bytes(keep.list_kept(tmp_path)) == work_bytes
    monkeypatch.setattr(generations, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _p: type("U", (), {"free": 10**9})())
    row = getattr(checks, _KEPT_NOTE)()
    assert row is not None
    assert f"{work_bytes} B taken" in row.found
