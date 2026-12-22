"""The terminal view's own tests stay quick (issue #2446, epic #1026).

A delivery on the view runs only the view's tests, so they must stay quick.
The tests are those ``src/dev_org/tui/module.toml`` lists under ``tests``;
their time is the sum of their entries in the committed ``.test_durations``,
the file CI already uses to split the suite into groups of like length.

The goal is 60 s. The tests take far longer today, so two checks hold them:
a ceiling at today's sum that fails a slower suite now, and the 60 s goal as
a strict expected failure that turns red once it is met, so the mark comes
off and the ceiling with it.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "src" / "dev_org" / "tui" / "module.toml"
DURATIONS = ROOT / ".test_durations"
LIMIT_SECONDS = 60.0
# Today's sum, 481.3 s, rounded up; the entries issue #2713 changed were recorded
# at a load average of 22 to 29 (22 December). Lower it when the view's tests get
# faster; never raise it.
CEILING_SECONDS = 490.0


# The two walks that were slowest until issue #2713: 80.6 s and 60.6 s, 141 s together.
SLOWEST_WALKS = (
    (
        "src/dev_org/tui/tests/test_top_key_timing.py::"
        "test_each_tab_on_a_project_screen_answers_within_a_fifth_of_a_second"
    ),
    (
        "src/dev_org/tui/tests/test_tui_quality_modules.py::"
        "test_switching_to_the_modules_view_and_moving_its_rows_stays_inside_a_tenth_of_a_second"
    ),
)
WALKS_LIMIT_SECONDS = 40.0


def view_test_folders(module_file: Path = MODULE) -> list[str]:
    """Return the test folders the view's module file lists."""
    declared = tomllib.loads(module_file.read_text(encoding="utf-8"))
    return list(declared["module"]["tests"])


def view_durations(durations: dict[str, float], folders: list[str]) -> dict[str, float]:
    """Keep the durations of the tests that live in one of ``folders``."""
    prefixes = tuple(folder.rstrip("/") + "/" for folder in folders)
    return {name: seconds for name, seconds in durations.items() if name.startswith(prefixes)}


def recorded_view_durations() -> dict[str, float]:
    """The committed durations of the view's own tests."""
    return view_durations(json.loads(DURATIONS.read_text(encoding="utf-8")), view_test_folders())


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
    assert recorded_view_durations()


def test_the_views_own_tests_stay_under_todays_ceiling() -> None:
    # Sums the committed durations file and reads no clock, so it needs no
    # speed mark: it gives the same answer on a loaded machine.
    message = over_limit_message(recorded_view_durations(), CEILING_SECONDS)
    assert message is None, message


def test_the_two_slowest_key_walks_stay_under_forty_seconds() -> None:
    """Issue #2713: a lookup by name, so a renamed walk fails here rather than going unwatched."""
    recorded = recorded_view_durations()
    walks = {name: recorded[name] for name in SLOWEST_WALKS}
    message = over_limit_message(walks, WALKS_LIMIT_SECONDS)
    assert message is None, message


@pytest.mark.xfail(strict=True, reason="the view's tests sum to far over 60 s today (issue #2446)")
def test_the_views_own_tests_recorded_durations_stay_below_the_limit() -> None:
    message = over_limit_message(recorded_view_durations())
    assert message is None, message


def test_a_slow_suite_is_refused_with_its_slowest_five_named() -> None:
    durations = {f"src/dev_org/tui/tests/test_x.py::test_{n}": float(n) for n in range(1, 13)}
    durations["tests/test_other.py::test_elsewhere"] = 500.0
    message = over_limit_message(view_durations(durations, ["src/dev_org/tui/tests"]))
    assert message is not None
    assert "78.0 s" in message
    named = [line.split()[-1] for line in message.splitlines()[1:]]
    assert named == [f"src/dev_org/tui/tests/test_x.py::test_{n}" for n in (12, 11, 10, 9, 8)]


def test_the_views_guide_names_the_command_for_its_own_tests() -> None:
    guide = (ROOT / "src" / "dev_org" / "tui" / "AGENTS.md").read_text(encoding="utf-8")
    assert "uv run pytest src/dev_org/tui" in guide
    assert "tests/test_tui_suite_time.py" in guide


def test_the_views_guide_records_both_measured_times_with_their_commits() -> None:
    """Issue #2510: the guide states each measured time and its commit."""
    guide = " ".join((ROOT / "src" / "dev_org" / "tui" / "AGENTS.md").read_text(encoding="utf-8").split())
    for mode in ("-n 0", "-n auto"):
        assert re.search(rf"\d+ s with `{mode}` at commit [0-9a-f]{{7,}}", guide), mode


def test_the_views_speed_skill_says_where_the_slowest_walks_spent_their_time() -> None:
    """Issue #2713: the skill gives a measured time for each part of the two walks."""
    page = ROOT / "skills" / "dev-org-tui-responsiveness" / "SKILL.md"
    skill = " ".join(page.read_text(encoding="utf-8").split())
    for part in ("writing the trace", "reading it", "opening the view", "a round of keys", "fixed pauses"):
        assert re.search(rf"{part} \d+\.\d s", skill), part


def test_a_quick_suite_passes() -> None:
    assert over_limit_message({"src/dev_org/tui/tests/test_x.py::test_a": 59.0}) is None
