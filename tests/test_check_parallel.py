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
