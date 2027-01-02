"""The terminal view's own tests stay quick (issue #2446, epic #1026).

A delivery on the view runs only the view's tests, so they must stay quick.
The tests are those ``src/dev_org/entries/tui/module.toml`` lists under ``tests``;
their time is the sum of their entries in the committed ``.test_durations``,
the file CI already uses to split the suite into groups of like length.

The goal is 60 s. The tests take far longer today, so two checks hold them:
a ceiling at today's sum that fails a slower suite now, and the 60 s goal as
a strict expected failure that turns red once it is met, so the mark comes
off and the ceiling with it.

A view test with no entry in the file still counts (issue #3352): it is found
in the test files themselves and counted at ``DEFAULT_SECONDS``, a guess above
the view's measured average, so filling in its real time later lowers the sum
rather than raising it.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from _view_test_ids import counted_durations, view_test_ids

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "src" / "dev_org" / "entries" / "tui" / "module.toml"
DURATIONS = ROOT / ".test_durations"
LIMIT_SECONDS = 60.0
# The guessed time of a view test the durations file has no entry for. It is
# above the measured average (2.6 s on 23 December), so a refresh that fills in
# the real times of ordinary tests lowers the sum.
DEFAULT_SECONDS = 3.0
# 23 December, commit 2c22fd09: 611.9 s recorded for 240 view tests plus 61
# guessed at 3.0 s, 794.9 s, rounded up. 27 December (issue #2713): 586.0 s once
# the big-trace key walks were timed again, rounded up. No CI run records
# per-test times yet (issue #3335); set it from the first one that does. Lower
# it when the view's tests get faster; never raise it. The one exception so far,
# 27 December (issue #5216): the Quality draft's decoupling chart (issue #5213)
# added a test that draws two projects, 3.5 s on a loaded laptop, and merged with
# no recorded time, so main went red; 589.6 s with it, rounded up. The supervisor
# raised it rather than drop a test the owner asked for.
# 30 December: nine view test files moved from tests/ into the view's own folder
# when every module took its tests in, so their 72 s now count here (654.0 s in
# all), rounded up. The tests did not get slower; the folder holds more of them.
# 31 December (issue #6474): the likeness gate's tests render every screen once,
# shared through a cache. That render was recorded at 0.004 s under the test that
# first paid it, so it was never counted. It now also draws the Stats and Upkeep
# tabs, and the new test that pays it records 26.8 s: 688.1 s in all, rounded up.
# 2 January: that left 0.9 s of room, so every delivery that added a view test
# went red on the ceiling whatever it changed: the owner's two chart fixes, even
# bars (#6901) and the real engine and model (#6905), both failed on it alone.
# The supervisor raised it once to 700 s, room for a few quick tests, and the
# slowest view tests are to be made quicker so it can come down again (#6918).
# 2 January (issue #6918): the five slowest view tests took 156.0 s between them
# and now take 66.6 s, measured together; 599.6 s in all, rounded up.
CEILING_SECONDS = 600.0
#: The most room the ceiling may leave above the recorded sum (issue #6918).
CEILING_ROOM_SECONDS = 10.0
#: The five slowest view tests of 2 January and the 156.0 s they took together.
FIVE_SLOWEST = (
    "src/dev_org/entries/tui/tests/test_stats_merges.py::test_stats_tab_keys_pick_charts_and_change_tabs_not_focus",
    "src/dev_org/entries/tui/tests/test_top_real_data.py::test_enter_on_every_project_tab_of_the_real_view_opens_without_a_crash",
    "src/dev_org/entries/tui/tests/test_picture_tests_leave_tree_clean.py::test_picture_tests_leave_the_tree_clean",
    "src/dev_org/entries/tui/tests/test_tui_quality_trend.py::test_the_coupling_trend_shows_each_count_per_day_from_the_kept_history",
    "src/dev_org/entries/tui/tests/test_likeness_same_screens.py::test_a_stats_import_only_pr_is_labelled_comparing_the_stats_and_upkeep_tabs",
)
FIVE_SLOWEST_BEFORE_SECONDS = 156.0
# This test runs the other view tests again in a process of its own, so its time
# is theirs counted twice; the sum leaves it out.
TWO_SLOWEST_WALKS = (
    "src/dev_org/entries/tui/tests/test_top_key_timing.py::test_each_tab_on_a_project_screen_answers_within_a_fifth_of_a_second",
    "src/dev_org/entries/tui/tests/test_tui_quality_modules.py::test_switching_to_the_modules_view_and_moving_its_rows_stays_inside_a_tenth_of_a_second",
)
TWO_WALKS_SECONDS = 40.0
NESTED_RUN = "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py::test_the_views_own_tests_run_alone_in_under_a_minute"
# The command a failure names: it measures the untimed view tests into the file.
RECORD_COMMAND = "uv run python scripts/record_view_durations.py"


def view_test_folders(module_file: Path = MODULE) -> list[str]:
    """Return the test folders and files the view's module file lists."""
    declared = tomllib.loads(module_file.read_text(encoding="utf-8"))
    return list(declared["module"]["tests"])


def view_durations(durations: dict[str, float], folders: list[str]) -> dict[str, float]:
    """Keep the durations of the tests that live in one of ``folders`` or in a listed file."""
    prefixes = tuple(folder.rstrip("/") + ("::" if folder.endswith(".py") else "/") for folder in folders)
    return {name: seconds for name, seconds in durations.items() if name.startswith(prefixes)}


def recorded_view_durations() -> dict[str, float]:
    """The committed durations of the view's own tests."""
    return view_durations(json.loads(DURATIONS.read_text(encoding="utf-8")), view_test_folders())


def counted_view_durations(durations: dict[str, float] | None = None) -> tuple[dict[str, float], list[str]]:
    """Every view test's time, a guess for those without one, and the tests that were guessed."""
    known = recorded_view_durations() if durations is None else durations
    known = {name: seconds for name, seconds in known.items() if name != NESTED_RUN}
    # A file the module lists twice (the folder and the file itself) is read once.
    ids = list(
        dict.fromkeys(
            test_id for test_id in view_test_ids(ROOT, view_test_folders()) if test_id != NESTED_RUN
        )
    )
    return counted_durations(known, ids, DEFAULT_SECONDS)


def slowest(durations: dict[str, float], count: int = 5) -> list[tuple[str, float]]:
    """Return the ``count`` slowest tests, slowest first."""
    return sorted(durations.items(), key=lambda item: item[1], reverse=True)[:count]


def guessed_note(guessed: int) -> str:
    """Say how many tests had no recorded time and what each was counted at."""
    return f"{guessed} of them had no recorded time and count {DEFAULT_SECONDS:.1f} s each"


def untimed_lines(guessed: list[str]) -> list[str]:
    """Name the tests that had no recorded time and the command that records it (issue #5208)."""
    if not guessed:
        return []
    named = [f"  {name}" for name in sorted(guessed)]
    return [
        "untimed, each counted at the guess:",
        *named,
        f"record their times, leaving the rest alone: {RECORD_COMMAND}",
    ]


def over_limit_message(
    durations: dict[str, float], limit: float = LIMIT_SECONDS, guessed: list[str] | None = None
) -> str | None:
    """Say why the tests are too slow, naming the slowest five and the guessed, or None when they are not."""
    total = sum(durations.values())
    if total <= limit:
        return None
    untimed = guessed or []
    lines = [f"{seconds:6.1f} s  {name}" for name, seconds in slowest(durations)]
    over = f"over {limit:.0f} s ({guessed_note(len(untimed))})"
    head = f"the terminal view's own tests take {total:.1f} s, {over}; slowest five:"
    return "\n".join([head, *lines, *untimed_lines(untimed)])


def test_the_module_file_lists_the_views_own_tests() -> None:
    named = view_test_folders()
    assert named == [
        "src/dev_org/entries/tui/tests",
        "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py",
    ]
    for path in named:
        assert (ROOT / path).exists(), path


def test_the_durations_file_knows_the_views_tests() -> None:
    assert recorded_view_durations()


def test_the_views_own_tests_stay_under_todays_ceiling() -> None:
    # Sums the committed durations file and reads no clock, so it needs no
    # speed mark: it gives the same answer on a loaded machine.
    durations, guessed = counted_view_durations()
    message = over_limit_message(durations, CEILING_SECONDS, guessed)
    assert message is None, message


@pytest.mark.xfail(strict=True, reason="the view's tests sum to far over 60 s today (issue #2446)")
def test_the_views_own_tests_recorded_durations_stay_below_the_limit() -> None:
    durations, guessed = counted_view_durations()
    message = over_limit_message(durations, LIMIT_SECONDS, guessed)
    assert message is None, message


def test_a_view_test_without_a_time_is_counted_at_the_default_and_named() -> None:
    first, *rest = view_test_ids(ROOT, view_test_folders())
    known = dict.fromkeys(rest, 1.0)
    durations, guessed = counted_view_durations(known)
    assert guessed == [first]
    assert durations[first] == DEFAULT_SECONDS
    message = over_limit_message(durations, 1.0, guessed)
    assert message is not None
    assert f"1 of them had no recorded time and count {DEFAULT_SECONDS:.1f} s each" in message.splitlines()[0]


def test_a_parametrized_test_counts_as_timed_by_any_of_its_cases() -> None:
    durations, guessed = counted_durations({"t.py::test_a[1]": 2.0}, ["t.py::test_a", "t.py::test_b"], 3.0)
    assert guessed == ["t.py::test_b"]
    assert sum(durations.values()) == 5.0


def test_the_default_is_above_the_views_measured_average() -> None:
    measured = {name: seconds for name, seconds in recorded_view_durations().items() if name != NESTED_RUN}
    average = sum(measured.values()) / len(measured)
    assert average < DEFAULT_SECONDS


def test_filling_in_the_missing_times_cannot_turn_the_ceiling_red() -> None:
    """Issue #3352: a refresh that only adds times for untimed tests keeps the guard green.

    The 99 view tests timed on 23 December took 113.7 s, 1.15 s each: below
    the default, as an average test is. Filled in at that time, the sum falls.
    The tests the file times at or below the default stand in for tests it
    has not timed yet, so this keeps its meaning once every test has a time.
    It fails only when filling in raises a sum or carries one under the ceiling
    over it; a breach already there is the ceiling test's to report (issue #5208).
    """
    recorded = recorded_view_durations()
    counted, untimed = counted_view_durations()
    defined = set(view_test_ids(ROOT, view_test_folders()))
    quick = {
        name
        for name, seconds in recorded.items()
        if seconds <= DEFAULT_SECONDS and "[" not in name and name in defined
    }
    before, guessed = counted_view_durations({n: s for n, s in recorded.items() if n not in quick})
    assert len(guessed) == len(untimed) + len(quick - {NESTED_RUN})
    after, still_guessed = counted_view_durations({**recorded, **dict.fromkeys(untimed, 113.7 / 99)})
    assert still_guessed == []
    assert sum(after.values()) <= sum(before.values())
    assert sum(after.values()) <= sum(counted.values())
    assert not stays_under_turns_over(sum(counted.values()), sum(after.values()))


def stays_under_turns_over(before: float, after: float, ceiling: float = CEILING_SECONDS) -> bool:
    """Whether a refresh carried a sum at or under ``ceiling`` over it."""
    return before <= ceiling < after


def test_a_breach_already_there_is_not_blamed_on_filling_in_times() -> None:
    assert not stays_under_turns_over(595.0, 589.5, ceiling=587.0)
    assert stays_under_turns_over(586.0, 588.0, ceiling=587.0)


def test_a_breach_with_untimed_tests_names_them_and_the_command_that_times_them() -> None:
    """Issue #5208: PR #5205 brought in three untimed view tests and the failure named none of them."""
    timed = {f"src/dev_org/entries/tui/tests/test_x.py::test_{n}": 1.0 for n in range(3)}
    new = [f"src/dev_org/entries/tui/tests/test_new.py::test_{n}" for n in "abc"]
    durations, guessed = counted_durations(timed, [*timed, *new], DEFAULT_SECONDS)
    message = over_limit_message(durations, 10.0, guessed)
    assert message is not None
    lines = message.splitlines()
    for name in new:
        assert f"  {name}" in lines
    assert lines[-1].endswith(RECORD_COMMAND)
    assert (ROOT / RECORD_COMMAND.rsplit(maxsplit=1)[-1]).is_file()


def test_a_breach_with_every_test_timed_names_no_command() -> None:
    message = over_limit_message({"src/dev_org/entries/tui/tests/test_x.py::test_a": 70.0})
    assert message is not None
    assert RECORD_COMMAND not in message


def test_a_slow_suite_is_refused_with_its_slowest_five_named() -> None:
    durations = {f"src/dev_org/entries/tui/tests/test_x.py::test_{n}": float(n) for n in range(1, 13)}
    durations["tests/test_other.py::test_elsewhere"] = 500.0
    message = over_limit_message(view_durations(durations, ["src/dev_org/entries/tui/tests"]))
    assert message is not None
    assert "78.0 s" in message
    named = [line.split()[-1] for line in message.splitlines()[1:]]
    assert named == [f"src/dev_org/entries/tui/tests/test_x.py::test_{n}" for n in (12, 11, 10, 9, 8)]


def test_the_views_guide_names_the_command_for_its_own_tests() -> None:
    guide = (ROOT / "src" / "dev_org" / "entries" / "tui" / "AGENTS.md").read_text(encoding="utf-8")
    assert "uv run pytest src/dev_org/entries/tui" in guide
    assert "tests/test_tui_suite_time.py" in guide


def test_the_views_guide_records_both_measured_times_with_their_commits() -> None:
    """Issue #2510: the guide states each measured time and its commit."""
    guide = " ".join(
        (ROOT / "src" / "dev_org" / "entries" / "tui" / "AGENTS.md").read_text(encoding="utf-8").split()
    )
    for mode in ("-n 0", "-n auto"):
        assert re.search(rf"\d+ s with `{mode}` at commit [0-9a-f]{{7,}}", guide), mode


def test_the_two_slowest_key_walks_stay_under_forty_seconds() -> None:
    """Issue #2713: the Tab walk and the Modules walk took 141 s together; now at most 40 s."""
    recorded = recorded_view_durations()
    walks = {name: recorded[name] for name in TWO_SLOWEST_WALKS}
    assert sum(walks.values()) <= TWO_WALKS_SECONDS, walks


def test_the_five_slowest_of_2_january_take_at_most_half_their_old_time() -> None:
    """Issue #6918: the five slowest view tests took 156.0 s together; now at most half."""
    recorded = recorded_view_durations()
    five = {name: recorded[name] for name in FIVE_SLOWEST}
    assert sum(five.values()) <= FIVE_SLOWEST_BEFORE_SECONDS / 2, five


def test_the_ceiling_leaves_at_most_ten_seconds_above_the_sum() -> None:
    """Issue #6918: a ceiling far above the sum would let a slower suite through unnoticed."""
    durations, _ = counted_view_durations()
    total = sum(durations.values())
    assert total <= CEILING_SECONDS <= total + CEILING_ROOM_SECONDS, total


def test_a_quick_suite_passes() -> None:
    assert over_limit_message({"src/dev_org/entries/tui/tests/test_x.py::test_a": 59.0}) is None


def test_the_record_command_times_new_view_tests_and_leaves_the_rest_alone(tmp_path: Path) -> None:
    """Issue #5208: as on PR #5205, new quick view tests are measured, and the ceiling then holds."""
    folder = tmp_path / "src" / "dev_org" / "entries" / "tui"
    (folder / "tests").mkdir(parents=True)
    (folder / "module.toml").write_text(
        '[module]\ntests = ["src/dev_org/entries/tui/tests"]\n', encoding="utf-8"
    )
    body = "def test_old():\n    pass\n\ndef test_new_a():\n    pass\n\ndef test_new_b():\n    pass\n"
    (folder / "tests" / "test_quick.py").write_text(body, encoding="utf-8")
    old = {
        "src/dev_org/entries/tui/tests/test_quick.py::test_old": 0.5,
        "tests/test_other.py::test_kept": 9.0,
    }
    (tmp_path / ".test_durations").write_text(json.dumps(old), encoding="utf-8")
    ids = [f"src/dev_org/entries/tui/tests/test_quick.py::test_{n}" for n in ("old", "new_a", "new_b")]
    before, guessed = _counted_in(old, ids)
    assert over_limit_message(before, 3.0, guessed) is not None
    script = ROOT / RECORD_COMMAND.rsplit(maxsplit=1)[-1]
    done = subprocess.run(
        [sys.executable, str(script), "--root", str(tmp_path)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    new = json.loads((tmp_path / ".test_durations").read_text(encoding="utf-8"))
    assert {name: new[name] for name in old} == old
    assert set(new) - set(old) == set(ids[1:])
    after, still_guessed = _counted_in(new, ids)
    assert still_guessed == []
    assert over_limit_message(after, 3.0, still_guessed) is None


def _counted_in(durations: dict[str, float], ids: list[str]) -> tuple[dict[str, float], list[str]]:
    """The view part of ``durations`` counted over ``ids``, with the default for the untimed."""
    return counted_durations(
        view_durations(durations, ["src/dev_org/entries/tui/tests"]), ids, DEFAULT_SECONDS
    )
