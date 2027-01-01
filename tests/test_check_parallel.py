"""The local check runs the suite in parallel on the cores shared by the lanes (#837, #4113)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.loop.limits import parse_limits
from dev_org.entries.commands import check
from dev_org.entries.commands.check import check_workers

if TYPE_CHECKING:
    import pytest


def test_twelve_cores_and_four_lanes_give_three_workers() -> None:
    """Each lane takes its share of the cores (issue #4113)."""
    assert check_workers.chosen({}, 12, lambda: 4) == (3, "12 cores shared by 4 lane(s)")


def test_a_one_core_machine_still_runs_one_worker() -> None:
    """A small machine never asks for zero workers."""
    assert check_workers.chosen({}, 1, lambda: 4)[0] == 1
    assert check_workers.chosen({}, None, lambda: 4)[0] == 1


def test_the_owner_can_name_the_worker_count() -> None:
    """DEVORG_TEST_WORKERS overrides the lanes' share; a bad value is ignored."""
    assert check_workers.chosen({"DEVORG_TEST_WORKERS": "5"}, 12, lambda: 4) == (
        5,
        "set by DEVORG_TEST_WORKERS",
    )
    assert check_workers.chosen({"DEVORG_TEST_WORKERS": "zero"}, 12, lambda: 4)[0] == 3


def test_the_check_writes_the_count_and_its_reason(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The check's output names the chosen count and why (issue #4113)."""
    monkeypatch.setenv("DEVORG_TEST_WORKERS", "3")
    assert check._test_workers() == 3  # noqa: SLF001 - direct contract test
    assert "test workers: 3 (set by DEVORG_TEST_WORKERS)" in capsys.readouterr().out


def test_the_loop_lanes_follow_the_loop_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """The lanes come from the loop's lane limits, so the real check divides by them."""
    monkeypatch.setattr(
        "dev_org.service.settings.load_limits", lambda: parse_limits("[limits]\nrunning_at_once = 4\n")
    )
    monkeypatch.setattr("dev_org.service.loop.loop_control.machine_room.places", lambda _limits: lambda: None)
    monkeypatch.delenv("DEVORG_TEST_WORKERS", raising=False)
    monkeypatch.setattr("os.cpu_count", lambda: 12)
    assert check_workers.current() == (3, "12 cores shared by 4 lane(s)")


def test_ci_names_a_group_the_split_returns_the_split_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI names a group and the pytest gate then runs only that group."""
    monkeypatch.setenv("DEVORG_TEST_SPLITS", "4")
    monkeypatch.setenv("DEVORG_TEST_GROUP", "3")
    monkeypatch.delenv("DEVORG_TEST_SEED", raising=False)
    assert check.split_args() == "--splits 4 --group 3 -p randomly --randomly-seed=0"
    monkeypatch.setenv("DEVORG_TEST_SEED", "4711")
    assert check.split_args() == "--splits 4 --group 3 -p randomly --randomly-seed=4711"


def test_an_unnamed_group_runs_the_whole_suite(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a split no group is dropped: the full suite still runs."""
    monkeypatch.delenv("DEVORG_TEST_SPLITS", raising=False)
    monkeypatch.delenv("DEVORG_TEST_GROUP", raising=False)
    assert check.split_args() == ""


def test_a_senseless_split_pair_is_ignored_not_half_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    """A split naming a group outside the count must not drop the other tests.

    A group number that no split owns (say group 9 of 4) would otherwise make
    a job run nothing while the tests that job should carry run nowhere; so a
    nonsensical pair ejects the split and runs the whole suite, which never
    loses a test.
    """
    monkeypatch.setenv("DEVORG_TEST_SPLITS", "4")
    monkeypatch.setenv("DEVORG_TEST_GROUP", "9")
    assert check.split_args() == ""
    monkeypatch.setenv("DEVORG_TEST_SPLITS", "zero")
    monkeypatch.setenv("DEVORG_TEST_GROUP", "3")
    assert check.split_args() == ""


def test_a_named_group_prints_a_full_replay_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check turns a group's seed into the command that replays it.

    A seed alone cannot rerun a failing group: the splits and the group decide
    which tests ran. So when CI names a group, the check prints one command
    that carries the split, the group and the seed together (t-GH-841).
    """
    monkeypatch.setenv("DEVORG_TEST_SPLITS", "4")
    monkeypatch.setenv("DEVORG_TEST_GROUP", "3")
    replay = check._group_replay("Using --randomly-seed=1234567")  # noqa: SLF001
    assert "--splits 4 --group 3" in replay
    assert "group 3 of 4" in replay
    assert "--randomly-seed=1234567" in replay
    assert "-p randomly" in replay


def test_no_group_prints_no_replay_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a named group the plain seed line stands alone."""
    monkeypatch.delenv("DEVORG_TEST_SPLITS", raising=False)
    monkeypatch.delenv("DEVORG_TEST_GROUP", raising=False)
    assert check._group_replay("Using --randomly-seed=1234567") == ""  # noqa: SLF001


def test_a_seedless_run_prints_no_replay_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """No seed means there is nothing to replay, so nothing is printed."""
    monkeypatch.setenv("DEVORG_TEST_SPLITS", "4")
    monkeypatch.setenv("DEVORG_TEST_GROUP", "3")
    assert check._group_replay("") == ""  # noqa: SLF001
