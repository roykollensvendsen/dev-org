"""A delivery's check step records the machine's load while it ran (issue #3264)."""

from __future__ import annotations

from dev_org.core.delivery.steps.delivery.check_load import machine_load


def test_a_check_step_records_the_machine_load() -> None:
    load = machine_load(lambda: (40.123, 44.0, 48.5))
    assert load == {"load_1m": 40.12, "load_5m": 44.0, "load_15m": 48.5}


def _no_load() -> tuple[float, float, float]:
    raise OSError


def test_a_machine_without_a_load_average_records_none() -> None:
    assert machine_load(_no_load) == {}
