"""The local check runs the suite in parallel on half the cores (#837)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.commands import check

if TYPE_CHECKING:
    import pytest


def test_the_check_uses_half_the_cores(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two deliveries side by side share the machine: each takes half."""
    monkeypatch.delenv("DEVORG_TEST_WORKERS", raising=False)
    monkeypatch.setattr(check.os, "cpu_count", lambda: 12)
    assert check._test_workers() == 6  # noqa: SLF001 - direct contract test


def test_a_one_core_machine_still_runs_one_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """A small machine never asks for zero workers."""
    monkeypatch.delenv("DEVORG_TEST_WORKERS", raising=False)
    monkeypatch.setattr(check.os, "cpu_count", lambda: 1)
    assert check._test_workers() == 1  # noqa: SLF001 - direct contract test


def test_the_owner_can_name_the_worker_count(monkeypatch: pytest.MonkeyPatch) -> None:
    """DEVORG_TEST_WORKERS overrides the default; a bad value is ignored."""
    monkeypatch.setattr(check.os, "cpu_count", lambda: 12)
    monkeypatch.setenv("DEVORG_TEST_WORKERS", "3")
    assert check._test_workers() == 3  # noqa: SLF001 - direct contract test
    monkeypatch.setenv("DEVORG_TEST_WORKERS", "zero")
    assert check._test_workers() == 6  # noqa: SLF001 - direct contract test


def test_ci_names_a_group_the_split_returns_the_split_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI names a group and the pytest gate then runs only that group."""
    monkeypatch.setenv("DEVORG_TEST_SPLITS", "4")
    monkeypatch.setenv("DEVORG_TEST_GROUP", "3")
    monkeypatch.delenv("DEVORG_TEST_SEED", raising=False)
    assert check.split_args() == "--splits 4 --group 3 --randomly-seed=0"
    monkeypatch.setenv("DEVORG_TEST_SEED", "4711")
    assert check.split_args() == "--splits 4 --group 3 --randomly-seed=4711"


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
