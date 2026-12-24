"""``dev-org scenario run --history --compare`` prints what changed between two kept runs (issue #3580)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org.cli import build_parser
from dev_org.commands import scenario as scenario_cmd
from dev_org.core.scenario_history import append_run
from dev_org.state import forms

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.scenario import ScenarioBoard

COMPARE = ("scenario", "run", "--history", "--compare")


@pytest.fixture(autouse=True)
def _own_state(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the history in a throwaway state folder."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))


def _main(*argv: str) -> int:
    return scenario_cmd.scenario(build_parser().parse_args(list(argv)))


def _case(key: str, outcome: str, *times: float | None) -> dict[str, object]:
    steps = ("pick_to_pr", "pr_to_green", "green_to_merge")
    return {"key": key, "outcome": outcome, **dict(zip(steps, times, strict=True))}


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
            }
        ],
        "added": ["fresh"],
        "removed": ["gone"],
    }


def test_compare_alone_starts_no_run(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(repo: str) -> ScenarioBoard:
        raise AssertionError(repo)

    monkeypatch.setattr(scenario_cmd, "BOARD_FACTORY", refuse)
    assert _main("scenario", "run", "--compare", "--repo", "me/test", "--file", "absent.toml") == 0
    assert "no scenario run has been kept yet" in capsys.readouterr().out
