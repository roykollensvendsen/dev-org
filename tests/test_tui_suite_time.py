"""The terminal view's own tests stay under a minute (issue #2446, epic #1026).

A delivery on the view runs only the view's tests, so they must stay quick.
The tests are those ``src/dev_org/tui/module.toml`` lists under ``tests``;
their time is the sum of their entries in the committed ``.test_durations``,
the file CI already uses to split the suite into groups of like length.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "src" / "dev_org" / "tui" / "module.toml"
DURATIONS = ROOT / ".test_durations"
LIMIT_SECONDS = 60.0


def view_test_folders(module_file: Path = MODULE) -> list[str]:
    """Return the test folders the view's module file lists."""
    declared = tomllib.loads(module_file.read_text(encoding="utf-8"))
    return list(declared["module"]["tests"])


def view_durations(durations: dict[str, float], folders: list[str]) -> dict[str, float]:
    """Keep the durations of the tests that live in one of ``folders``."""
    prefixes = tuple(folder.rstrip("/") + "/" for folder in folders)
    return {name: seconds for name, seconds in durations.items() if name.startswith(prefixes)}


def slowest(durations: dict[str, float], count: int = 5) -> list[tuple[str, float]]:
    """Return the ``count`` slowest tests, slowest first."""
    return sorted(durations.items(), key=lambda item: item[1], reverse=True)[:count]


def over_limit_message(durations: dict[str, float], limit: float = LIMIT_SECONDS) -> str | None:
    """Say why the tests are too slow, naming the slowest five, or None when they are not."""
    total = sum(durations.values())
    if total <= limit:
        return None
    lines = [f"{seconds:6.1f} s  {name}" for name, seconds in slowest(durations)]
    head = f"the terminal view's own tests take {total:.1f} s, over {limit:.0f} s; slowest five:"
    return "\n".join([head, *lines])


def test_the_module_file_lists_the_views_own_tests() -> None:
    folders = view_test_folders()
    assert folders == ["src/dev_org/tui/tests"]
    for folder in folders:
        assert (ROOT / folder).is_dir(), folder


def test_the_durations_file_knows_the_views_tests() -> None:
    durations = json.loads(DURATIONS.read_text(encoding="utf-8"))
    assert view_durations(durations, view_test_folders())


def test_the_views_own_tests_recorded_durations_stay_below_the_limit() -> None:
    # Sums the committed durations file and reads no clock, so it needs no
    # speed mark: it gives the same answer on a loaded machine.
    durations = json.loads(DURATIONS.read_text(encoding="utf-8"))
    message = over_limit_message(view_durations(durations, view_test_folders()))
    assert message is None, message


def test_a_slow_suite_is_refused_with_its_slowest_five_named() -> None:
    durations = {f"src/dev_org/tui/tests/test_x.py::test_{n}": float(n) for n in range(1, 13)}
    durations["tests/test_other.py::test_elsewhere"] = 500.0
    message = over_limit_message(view_durations(durations, ["src/dev_org/tui/tests"]))
    assert message is not None
    assert "78.0 s" in message
    named = [line.split()[-1] for line in message.splitlines()[1:]]
    assert named == [f"src/dev_org/tui/tests/test_x.py::test_{n}" for n in (12, 11, 10, 9, 8)]


def test_the_views_guide_records_its_tests_time_serially_and_in_parallel() -> None:
    guide = (ROOT / "src" / "dev_org" / "tui" / "AGENTS.md").read_text(encoding="utf-8")
    assert "uv run pytest src/dev_org/tui" in guide
    assert "- serial: " in guide
    assert "- `-n auto`: " in guide


def test_a_quick_suite_passes() -> None:
    assert over_limit_message({"src/dev_org/tui/tests/test_x.py::test_a": 59.0}) is None
