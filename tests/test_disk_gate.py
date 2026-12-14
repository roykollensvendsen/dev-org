"""t-GH-823 disk gates: the work folder and /tmp have room before a delivery runs.

On 14 December 2026 the shared ``/tmp`` (in memory on the rig) filled to 9.3
GB and every local check failed with ``Disk quota exceeded``, so nothing
merged until a person cleaned 970 entries by hand. These tests pin the two
gates that prevent it: ``dev-org doctor`` warns once the work folder's disk
or /tmp is more than 80 % full, and the loop pauses a new delivery when
either has less than the documented free floor.
"""

from __future__ import annotations

from pathlib import Path

from dev_org import service
from dev_org.commands import doctor
from dev_org.core import disk as disk_core


def _space(*, free: int, total: int) -> disk_core.DiskSpace:
    """One DiskSpace figure with the free and total set."""
    return disk_core.DiskSpace(free_bytes=free, total_bytes=total, used_bytes=total - free)


def test_diskspace_measure_reports_free_and_percent():
    """``disk_usage`` gives free, total and the full percentage for a real folder."""
    space = disk_core.DiskSpace.measure(Path("/tmp"))  # noqa: S108 - measuring the rig's temp folder
    assert space.free_bytes is not None
    assert space.total_bytes is not None
    assert space.used_bytes is not None
    assert 0.0 <= (space.percent_full or 0.0) <= 100.0


def test_diskspace_measure_unknown_for_missing_folder():
    """An unreadable filesystem is unknown, never zero."""
    space = disk_core.DiskSpace.measure(Path("/no/such/path"))
    assert space.free_bytes is None
    assert space.percent_full is None


def test_free_text_names_free_bytes_and_percent():
    """The free-space line names how much is free and how full it is."""
    space = _space(free=2 * 1024**3, total=10 * 1024**3)
    text = disk_core.free_text(space)
    assert "free" in text
    assert "% full" in text


def test_a_full_disk_makes_a_note_not_ok(monkeypatch):
    """AC3: more than 80 % full on either folder warns as a note, never MISSING."""
    full = _space(free=1024, total=10 * 1024**3)
    monkeypatch.setattr(doctor, "_disk_pairs", lambda: {"work": full, "tmp": full})
    row = doctor._check_disk()  # noqa: SLF001 - the seam under test
    assert row.name == "disk"
    assert row.state == "note"
    assert "90 % full" in row.found


def test_a_roomy_disk_reads_ok(monkeypatch):
    """Room on both folders keeps the row ok."""
    roomy = _space(free=100 * 1024**3, total=200 * 1024**3)
    monkeypatch.setattr(doctor, "_disk_pairs", lambda: {"work": roomy, "tmp": roomy})
    row = doctor._check_disk()  # noqa: SLF001 - the seam under test
    assert row.state == "ok"


def test_disk_is_not_a_required_check():
    """A full disk is a finding for the loop, never the doctor exit code."""
    assert "disk" in doctor.NOT_REQUIRED


def test_the_loop_gate_reports_a_shortage_when_the_disk_is_low(monkeypatch):
    """AC3: less than the free floor on either folder pauses new deliveries."""
    scarce = _space(free=1024, total=10 * 1024**3)
    monkeypatch.setattr(disk_core.DiskSpace, "measure", lambda path: scarce)
    reason = service._disk_shortage()  # noqa: SLF001 - the gate under test
    assert reason is not None
    assert reason.startswith("low disk:")


def test_the_loop_gate_stays_silent_when_the_disk_is_roomy(monkeypatch):
    """A clear floor on both folders starts the delivery normally."""
    roomy = _space(free=100 * 1024**3, total=200 * 1024**3)
    monkeypatch.setattr(disk_core.DiskSpace, "measure", lambda path: roomy)
    assert service._disk_shortage() is None  # noqa: SLF001 - the gate under test
