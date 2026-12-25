"""The delivery work folder: one per-attempt scratch, cleaned at loop start (t-GH-823).

A delivery attempt keeps everything it makes in one work folder on disk under
the state (the settings' ``[project] scratch_dir``), never in /tmp, which lives
in memory on the rig and filled up on 14 December, breaking every delivery's
local checks with ``Disk quota exceeded``. The engine starts there and the
checks get ``TMPDIR`` inside it; the folder is removed when the attempt ends,
and the loop removes whatever a dead attempt left behind. These tests prove the
clean-up and disk-gate rules deterministically, without a delivery or an engine.
"""

from __future__ import annotations

import os
import pathlib
import tempfile

import pytest  # noqa: TC002 - only the annotation uses pytest in this file

from dev_org import service as service_module
from dev_org import settings
from dev_org.agents.acp import AcpAdapter, process
from dev_org.core import delivery as delivery_module
from dev_org.state import forms

#: The owner-marker name the clean-up reads; mirroring the delivery module's
#: constant so a rename there is caught by this test failing.
OWNER = delivery_module.SCRATCH_OWNER_FILE


def _write(root: pathlib.Path, rel: str, size: int = 4) -> None:
    """Write a ``size``-byte file under ``root`` to give a folder a measurable size."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_dir_size_counts_every_file_in_the_folder() -> None:
    """forms.dir_size is the bytes a folder and everything in it occupy."""
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)
        _write(base, "a.txt", 10)
        _write(base / "sub", "b.txt", 12)
        assert forms.dir_size(base) == 22


def test_scratch_dir_defaults_under_the_state_work_folder() -> None:
    """The work folder lives under the state folder, never in /tmp (t-GH-823)."""
    root = forms.state_dir()
    assert str(forms.scratch_dir(root)).startswith(str(root / "work"))


def test_clean_scratch_removes_a_dead_attempts_folder_and_counts_the_bytes() -> None:
    """clean_scratch removes a scratch whose owner is gone and returns freed bytes.

    A scratch folder carries the pid of the process that owns it. When that
    process is dead the folder is stale — an attempt that no longer runs — and
    the loop's start-up clean-up removes it, returning how much it freed so the
    log can say so (t-GH-823 AC2).
    """
    with tempfile.TemporaryDirectory() as td:
        scratch = pathlib.Path(td) / "scratch"
        live = scratch / "t-GH-live"
        dead = scratch / "t-GH-dead"
        live.mkdir(parents=True)
        dead.mkdir(parents=True)
        # A live attempt's folder names this very process (still running).
        (live / OWNER).write_text(str(os.getpid()), encoding="utf-8")
        _write(live, "engine/log", 30)
        # A dead attempt's folder names a pid that is no longer running.
        (dead / OWNER).write_text("999999999", encoding="utf-8")
        _write(dead, "engine/log", 50)

        freed = delivery_module.clean_scratch(scratch)

        assert freed >= 50
        assert not dead.exists()
        assert live.exists()  # a live attempt's scratch is never touched


def test_clean_scratch_leaves_folders_with_no_or_unknown_owner_alone() -> None:
    """A folder without an owner marker, or with an unreadable one, is never deleted.

    The clean-up must not delete on a guess: a folder dev-org did not shape, or
    whose marker cannot be read, belongs to someone else and is left alone.
    """
    with tempfile.TemporaryDirectory() as td:
        scratch = pathlib.Path(td) / "scratch"
        no_marker = scratch / "t-GH-anonymous"
        bad_marker = scratch / "t-GH-bad"
        no_marker.mkdir(parents=True)
        bad_marker.mkdir(parents=True)
        (bad_marker / OWNER).write_text("not-a-number", encoding="utf-8")

        freed = delivery_module.clean_scratch(scratch)

        assert freed == 0
        assert no_marker.exists()
        assert bad_marker.exists()


def test_clean_scratch_is_a_noop_when_the_work_folder_is_missing() -> None:
    """A missing work folder has nothing to clean and frees nothing."""
    missing = pathlib.Path("x-does-not-exist-y")
    assert not missing.exists()
    assert delivery_module.clean_scratch(missing) == 0


def test_scratch_pause_reason_is_none_when_there_is_room_and_reason_when_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The loop pauses with a reason only when the work folder's disk is too full.

    t-GH-823 AC3: a delivery must not start when the work folder's disk (or /tmp)
    has less than two gigabytes free, because the engine starts and the checks
    write there. This proves the gate turns a low-free figure into a named reason
    and a comfortable figure into None, by standing in for the disk probe.
    """
    work_root = pathlib.Path("/x-work/scratch")
    probe = {work_root: (1_000_000_000_000, 500_000_000_000_000)}  # tmp mount always has room

    def almost_full(path: pathlib.Path) -> tuple[int, int]:
        if path == work_root:
            return (1_000_000_000_000, 1_000_000_000)
        return probe.get(path, (1_000_000_000_000, 500_000_000_000_000))

    monkeypatch.setattr(delivery_module, "directory_usage", almost_full)
    reason = delivery_module.scratch_pause_reason(work_root)
    assert reason is not None
    assert "2 GB free" in reason

    monkeypatch.setattr(delivery_module, "directory_usage", lambda _path: (1_000_000_000_000, 50_000_000_000))
    assert delivery_module.scratch_pause_reason(work_root) is None


def test_scratch_warning_names_a_mount_more_than_80_percent_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Doctor's and the loop's warning rule: a mount over 80 % full is named."""
    work_root = pathlib.Path("/x-work/scratch")

    def almost_full(path: pathlib.Path) -> tuple[int, int]:
        if path == work_root:
            return (1_000_000_000_000, 20_000_000_000)
        return (1_000_000_000_000, 500_000_000_000)

    monkeypatch.setattr(delivery_module, "directory_usage", almost_full)
    warning = delivery_module.scratch_warning(work_root)
    assert warning is not None
    assert "80" in warning

    monkeypatch.setattr(
        delivery_module, "directory_usage", lambda _path: (1_000_000_000_000, 500_000_000_000)
    )
    assert delivery_module.scratch_warning(work_root) is None


def test_the_adapter_nests_an_attempts_scratch_in_the_work_folder() -> None:
    """The per-attempt scratch folder sits under the configured work folder.

    The adapter is handed the work folder (the settings' ``[project] scratch_dir``);
    the attempt's scratch is a subfolder of it with a safe name derived from the
    task id, so two attempts never share a scratch folder.
    """
    with tempfile.TemporaryDirectory() as td:
        adapter = AcpAdapter(command="fake", version="test", scratch_root=pathlib.Path(td))
        scratch = process.make_scratch(adapter.scratch_root, "t-GH-42")
        assert scratch is not None
        assert str(scratch).startswith(str(pathlib.Path(td)))
        assert scratch.name == process.scratch_name("t-GH-42")
        process.remove_scratch(scratch)
        assert not scratch.exists()


# --------------------------------------------------------------------------
# The settings read: the work folder comes from [project] scratch_dir, and the
# service-level pause gate reads the same disk rule the loop and doctor use.
# --------------------------------------------------------------------------


def test_scratch_dir_reads_the_settings_setting_when_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """The work folder is the settings' [project] scratch_dir, expanded from ~."""
    monkeypatch.setattr(settings, "project_settings", lambda: {"scratch_dir": "~/custom/scratch"})
    resolved = settings.scratch_dir()
    assert resolved == pathlib.Path("~/custom/scratch").expanduser()
    assert str(resolved).startswith(str(pathlib.Path.home()))


def test_scratch_dir_defaults_under_the_state_when_not_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no [project] scratch_dir, the work folder is the state's work/scratch."""
    monkeypatch.setattr(settings, "project_settings", dict)
    assert settings.scratch_dir() == forms.scratch_dir()


def test_refill_paths_default_to_the_design_note_and_the_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #4310: without settings the refill reads today's two documents."""
    monkeypatch.setattr(settings, "project_settings", dict)
    module_map, spec = settings.refill_paths()
    assert module_map == pathlib.Path("docs/design/module-map.md")
    assert spec == pathlib.Path("spec/README.md")


def test_refill_paths_read_the_project_settings_when_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #4310: a project names its own module map and specification."""
    monkeypatch.setattr(
        settings,
        "project_settings",
        lambda: {"module_map": "docs/my-map.md", "spec": "spec/tool.md"},
    )
    module_map, spec = settings.refill_paths()
    assert module_map == pathlib.Path("docs/my-map.md")
    assert spec == pathlib.Path("spec/tool.md")


def test_the_loop_pause_reason_uses_the_work_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The service's loop pause reason follows the disk gate on the work folder."""
    monkeypatch.setattr(service_module, "_scratch_dir", lambda: tmp_path)
    monkeypatch.setattr(service_module, "scratch_pause_reason", lambda root: f"blocked on {root}")
    assert service_module._loop_disk_pause_reason() == f"blocked on {tmp_path}"  # noqa: SLF001


def test_a_work_folder_not_made_yet_does_not_pause_the_loop(tmp_path: pathlib.Path) -> None:
    """A missing work folder is no measure of the disk, so the loop goes on.

    The disk reading of a folder that does not exist is (0, 0). Read as
    "0 bytes free" it paused every delivery on a fresh machine for good.
    """
    assert delivery_module.scratch_pause_reason(tmp_path / "not-made-yet") is None
