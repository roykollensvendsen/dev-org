"""``dev-org scenario run --compare`` prints what changed between two kept runs (issues #3578 and #3580)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, NoReturn

import pytest

from dev_org.cli import build_parser
from dev_org.core.generation.scenarios.scenario_history import append_run
from dev_org.entries.commands import scenario as scenario_cmd
from dev_org.entries.commands.scenario import scenario_run
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib

COMPARE = ("scenario", "run", "--history", "--compare")
COMPARE_ALONE = ("scenario", "run", "--compare")


@pytest.fixture(autouse=True)
def _own_state(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the history in a throwaway state folder."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))


def _main(*argv: str) -> int:
    return scenario_cmd.scenario(build_parser().parse_args(list(argv)))


def _case(key: str, outcome: str, *times: float | None, expected: str | None = None) -> dict[str, object]:
    steps = ("pick_to_pr", "pr_to_green", "green_to_merge")
    case: dict[str, object] = {"key": key, "outcome": outcome, **dict(zip(steps, times, strict=True))}
    if expected is not None:
        case["expected"] = expected
    return case


def _keep(started: str, *cases: dict[str, object], scenario: str = "synthetic") -> None:
    record: dict[str, object] = {"scenario": scenario, "commit": f"c{started}", "started": started}
    append_run(forms.scenario_history_path(), {**record, "cases": list(cases)})


def _keep_two_runs() -> None:
    """Two runs of one scenario, with a run of another between them."""
    _keep("1", _case("easy", "merged", 12.0, 40.0, 5.0), _case("gone", "merged", 1.0, 1.0, 1.0))
    _keep("2", _case("easy", "refused", 99.0, 99.0, 99.0), scenario="other")
    _keep("3", _case("easy", "timed-out", 10.5, 55.0, None), _case("fresh", "merged", 1.0, 1.0, 1.0))


def test_compare_prints_a_line_per_shared_case_then_the_lone_ones(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _keep_two_runs()
    steps = "pick to pull request -1.5s, pull request to green +15s, green to merge not measured"
    assert _main(*COMPARE) == 0
    assert capsys.readouterr().out.splitlines() == [
        "dev-org scenario: synthetic from 1 at c1 to 3 at c3",
        f"  easy: merged -> timed-out; {steps}",
        "  fresh: only in the newest run",
        "  gone: only in the earlier run",
    ]


def test_compare_without_a_kept_run_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    assert _main(*COMPARE) == 0
    assert capsys.readouterr().out == "dev-org scenario: no scenario run has been kept yet\n"


def test_compare_without_an_earlier_run_of_the_scenario_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    _keep("1", scenario="other")
    _keep("2")
    assert _main(*COMPARE) == 0
    reason = "there is no earlier run of scenario synthetic to compare with"
    assert capsys.readouterr().out == f"dev-org scenario: {reason}\n"
    assert _main(*COMPARE, "--json") == 0
    printed = json.loads(capsys.readouterr().out)
    assert (printed["missing"], printed["earlier"], printed["changes"]) == (reason, None, [])


def test_compare_prints_one_json_object(capsys: pytest.CaptureFixture[str]) -> None:
    _keep_two_runs()
    assert _main(*COMPARE, "--json") == 0
    assert json.loads(capsys.readouterr().out) == {
        "missing": "",
        "earlier": {"scenario": "synthetic", "commit": "c1", "started": "1"},
        "newest": {"scenario": "synthetic", "commit": "c3", "started": "3"},
        "changes": [
            {
                "key": "easy",
                "old_outcome": "merged",
                "new_outcome": "timed-out",
                "seconds": {"pick_to_pr": -1.5, "pr_to_green": 15.0, "green_to_merge": None},
                "expected": "?",
                "reached_earlier": False,
                "reached_newest": False,
                "worse": False,
            }
        ],
        "worse": [],
        "added": ["fresh"],
        "removed": ["gone"],
    }


def test_compare_prints_one_line_per_case(capsys: pytest.CaptureFixture[str]) -> None:
    """``--compare`` needs no ``--history``: it names both runs, then each case (issue #3578)."""
    _keep("10:00", _case("easy", "merged", 12.0, 40.0, 5.0), _case("cut-off", "merged", 1.0, None, 3.0))
    _keep("11:00", _case("easy", "merged", 10.5, 55.0, 5.0), _case("cut-off", "timed-out", 2.0, 9.0, None))
    assert _main(*COMPARE_ALONE) == 0
    easy = "pick to pull request -1.5s, pull request to green +15s, green to merge +0s"
    cut_off = "pick to pull request +1s, pull request to green not measured, green to merge not measured"
    assert capsys.readouterr().out.splitlines() == [
        "dev-org scenario: synthetic from 10:00 at c10:00 to 11:00 at c11:00",
        f"  easy: merged -> merged; {easy}",
        f"  cut-off: merged -> timed-out; {cut_off}",
    ]


def test_compare_prints_the_same_as_json(capsys: pytest.CaptureFixture[str]) -> None:
    """``--compare --json`` holds the runs, outcomes and changes the text shows (issue #3578)."""
    _keep_two_runs()
    assert _main(*COMPARE_ALONE, "--json") == 0
    printed = json.loads(capsys.readouterr().out)
    assert (printed["earlier"]["started"], printed["earlier"]["commit"]) == ("1", "c1")
    assert (printed["newest"]["started"], printed["newest"]["commit"]) == ("3", "c3")
    assert printed["changes"] == [
        {
            "key": "easy",
            "old_outcome": "merged",
            "new_outcome": "timed-out",
            "seconds": {"pick_to_pr": -1.5, "pr_to_green": 15.0, "green_to_merge": None},
            "expected": "?",
            "reached_earlier": False,
            "reached_newest": False,
            "worse": False,
        }
    ]
    assert (printed["added"], printed["removed"], printed["worse"]) == (["fresh"], ["gone"], [])


def test_compare_without_an_earlier_run_says_so_and_starts_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even with a project and a file named, ``--compare`` resets nothing and starts no loop (issue #3578)."""

    def refuse(*args: object) -> NoReturn:
        raise AssertionError(args)

    monkeypatch.setattr(scenario_cmd, "BOARD_FACTORY", refuse)
    monkeypatch.setattr(scenario_run, "LOOP_FACTORY", refuse)
    monkeypatch.setattr(scenario_run, "WATCH_FACTORY", refuse)
    file = "example/scenario/scenario.toml"
    asked = (*COMPARE_ALONE, "--repo", "me/test", "--file", file)
    assert _main(*asked) == 0
    assert capsys.readouterr().out == "dev-org scenario: no scenario run has been kept yet\n"
    _keep("1")
    assert _main(*asked) == 0
    reason = "there is no earlier run of scenario synthetic to compare with"
    assert capsys.readouterr().out == f"dev-org scenario: {reason}\n"


def test_compare_exits_1_and_names_a_case_that_got_worse(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _keep("1", _case("easy", "merged", 12.0, 40.0, 5.0, expected="merged"))
    _keep("2", _case("easy", "timed-out", 10.5, 55.0, None, expected="merged"))
    assert _main(*COMPARE) == 1
    assert "  easy: merged -> timed-out;" in capsys.readouterr().out
    assert _main(*COMPARE, "--json") == 1
    printed = json.loads(capsys.readouterr().out)
    assert printed["worse"] == ["easy"]
    assert printed["changes"][0]["worse"] is True


def test_compare_exits_0_and_names_no_case_when_none_got_worse(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _keep("1", _case("easy", "merged", 12.0, 40.0, 5.0, expected="merged"))
    _keep("2", _case("easy", "merged", 10.5, 55.0, 5.0, expected="merged"))
    assert _main(*COMPARE) == 0
    assert "WORSE" not in capsys.readouterr().out
    assert _main(*COMPARE, "--json") == 0
    assert json.loads(capsys.readouterr().out)["worse"] == []


def test_compare_exits_0_for_a_repair_and_does_not_name_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _keep("1", _case("easy", "timed-out", 10.5, None, None, expected="merged"))
    _keep("2", _case("easy", "merged", 12.0, 40.0, 5.0, expected="merged"))
    assert _main(*COMPARE) == 0
    assert "WORSE" not in capsys.readouterr().out
    assert _main(*COMPARE, "--json") == 0
    printed = json.loads(capsys.readouterr().out)
    assert (printed["worse"], printed["changes"][0]["worse"]) == ([], False)


def test_compare_exits_0_when_the_kept_runs_hold_no_expected_outcome(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A run kept before this change has no expected field, so its cases are not judged."""
    _keep("1", _case("easy", "merged", 12.0, 40.0, 5.0))
    _keep("2", _case("easy", "timed-out", 10.5, 55.0, None))
    assert _main(*COMPARE) == 0
    assert "WORSE" not in capsys.readouterr().out
    assert _main(*COMPARE, "--json") == 0
    assert json.loads(capsys.readouterr().out)["worse"] == []
