"""The doctor story tests read nothing from the machine they run on (t-GH-1991).

``dev-org doctor`` adds four notes it reads from the machine itself: the
scratch disk, what dev-org keeps aside, engine processes left in an ended
delivery and closed lesson issues with no lesson file. On 20 December the
doctor story tests in ``test_cli_show`` failed on the supervisor's machine
("2 notes" where the story says "1 note") while CI on the same main passed.

These tests pin that the story holds all four notes: with every real
reader set to fail if called, doctor still runs; and on a machine whose
disk is full and whose delivery folder holds a marked engine process, the
four doctor story tests still pass.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.delivery.attempts.delivery_upkeep import scratch as delivery_package
from dev_org.entries.commands import doctor as doctor_module
from dev_org.entries.commands import lessons as lessons_module
from dev_org.entries.commands.doctor import checks as checks_module
from dev_org.entries.commands.status.tests import test_cli_show as story

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: The four note readers, by the module that owns them and their name.
READERS = (
    (doctor_module, "_check_scratch_disk"),
    (doctor_module, "_kept_note"),
    (doctor_module, "_leftover_process_note"),
    (doctor_module, "backup_note"),
    (checks_module, "_check_scratch_disk"),
    (checks_module, "_kept_note"),
    (checks_module, "_leftover_process_note"),
    (checks_module.delivery_core, "scratch_warning"),
    (checks_module.keep, "list_kept"),
    (checks_module.proc, "processes_with_cwd"),
    (lessons_module, "doctor_note"),
)


def _refuse(*_args: object, **_kwargs: object) -> None:
    """A note reader the doctor story must never reach."""
    msg = "the doctor story read the machine's own state"
    raise AssertionError(msg)


def test_doctor_reads_no_machine_state(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With every note reader set to fail, the held story still runs doctor."""
    for owner, name in READERS:
        monkeypatch.setattr(owner, name, _refuse)
    story.hold_story(monkeypatch)
    assert cli.main(["doctor"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "all 14 in place, 1 note"


def _make_machine_untidy(monkeypatch: pytest.MonkeyPatch, folder: pathlib.Path) -> None:
    """A machine whose disk is over 80 % full, with a marked process in a delivery folder."""
    monkeypatch.setattr(delivery_package, "directory_usage", lambda _path: (100, 5))
    monkeypatch.setattr(checks_module, "_ended_delivery_folders", lambda: [folder])
    stray = SimpleNamespace(pid=4242, owner="", command="uv run dev-org check")
    monkeypatch.setattr(checks_module.proc, "processes_with_cwd", lambda _folder: [stray])


def test_the_untidy_machine_would_add_notes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    """Read for real, the untidy machine adds a disk note and a process note."""
    _make_machine_untidy(monkeypatch, tmp_path)
    story.hold_story(monkeypatch)
    for reader in ("_check_scratch_disk", "_leftover_process_note"):
        monkeypatch.setattr(doctor_module, reader, getattr(checks_module, reader))
    assert cli.main(["doctor"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "all 14 in place, 3 notes"
    assert any(line.startswith("  scratch ") for line in lines)
    assert any("4242" in line for line in lines)


#: The four doctor story tests that count the notes, each run as the story runs it.
STORY_TESTS: dict[str, Callable[[pytest.MonkeyPatch, pytest.CaptureFixture[str]], None]] = {
    "checks in order": lambda _mp, cap: story.test_doctor_makes_the_checks_del_e2_names_in_their_order(cap),
    "required missing": story.test_doctor_counts_and_exits_one_when_a_required_check_is_missing,
    "optional missing": story.test_doctor_exits_zero_when_only_a_non_required_check_is_missing,
    "source down": story.test_doctor_never_exits_three_when_a_source_is_down,
}


@pytest.mark.parametrize("name", sorted(STORY_TESTS))
def test_doctor_story_passes_on_an_untidy_machine(
    name: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: pathlib.Path,
) -> None:
    """A full disk and a marked process leave the story's "1 note" unchanged."""
    _make_machine_untidy(monkeypatch, tmp_path)
    story.hold_story(monkeypatch)
    STORY_TESTS[name](monkeypatch, capsys)
