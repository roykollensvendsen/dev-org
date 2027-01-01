"""A misheard number is refused whole, never taken for a near one (VOICE-R20).

The operator is often driving, so a number one away from a running
issue must not steer that issue. These play a steer tool against a
copy of the reference fixture where only issue 12 runs, and prove that
a refused number steers nothing, names what would fit, ends with one
step (VOICE-R33), and leaves no code a second step could spend.
"""

from __future__ import annotations

import json
import pathlib
import shutil
from typing import Any

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import SIMULATED_PREFIX, check_say
from dev_org.entries.voice.steer import SteerService

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"
SAY_TEXT = "Keep the currency symbol in front of the amount."


def only_twelve_runs(tmp_path: pathlib.Path) -> tuple[SteerService, pathlib.Path]:
    """A steer service over a fixture where issue 12 runs and issue 13 is gone."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    board_path = shop / "board.json"
    board = json.loads(board_path.read_text())
    issues = [issue for issue in board["issues"] if issue["issue"] != 13]
    for issue in issues:
        if issue["issue"] == 12:
            issue["state"] = "running"
    board["issues"] = issues
    board_path.write_text(json.dumps(board, indent=2) + "\n")
    service = LookService(fixture_dir=shop, state_dir=tmp_path / "state", simulated=True)
    return SteerService(service), shop


def say_of(answer: dict[str, Any]) -> str:
    """The say without its simulate prefix."""
    return str(answer["say"]).removeprefix(SIMULATED_PREFIX)


def assert_no_code(steer: SteerService, tool: str, answer: dict[str, Any]) -> None:
    """No code was given, none is open, and a guessed one acts on nothing."""
    assert "code" not in answer
    assert "confirm_with" not in answer
    assert steer.codes.open_code is None
    second = steer.call(tool, {"code": "ABCD"})
    assert second["outcome"] == "refused"
    assert second["reason"] == "code_unknown"


def test_words_to_issue_13_while_only_12_runs_are_refused_naming_12(tmp_path: pathlib.Path) -> None:
    """Issue 13 is one away from the running issue 12, and is never taken for it."""
    steer, shop = only_twelve_runs(tmp_path)
    before = (shop / "log.json").read_text()
    answer = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    assert answer["outcome"] == "refused"
    assert answer["reason"] == "no_such_issue"
    assert answer["data"]["issue"] == 13
    assert [item["issue"] for item in answer["data"]["running"]] == [12]
    assert say_of(answer) == (
        "There is no issue 13 in this project. Nothing was sent. Running now: issue 12, empty cart message."
    )
    assert check_say(answer["say"]) == []
    assert_no_code(steer, "devorg_say", answer)
    assert (shop / "log.json").read_text() == before


def test_stopping_an_open_issue_that_is_not_running_is_refused_with_its_state(
    tmp_path: pathlib.Path,
) -> None:
    """Issue 17 is open and ready, not running: the refusal says so and gives one step."""
    steer, shop = only_twelve_runs(tmp_path)
    before = (shop / "log.json").read_text()
    answer = steer.call("devorg_say", {"issue": 17, "text": "Stop."})
    assert answer["outcome"] == "refused"
    assert answer["reason"] == "not_running"
    assert answer["data"]["issue_object"]["state"] == "ready"
    spoken = say_of(answer)
    assert spoken == (
        "Nothing is running on issue 17, delivery date email, so nobody would hear that. "
        "It is ready. Nothing was sent. Running now: issue 12, empty cart message."
    )
    assert spoken.endswith("Running now: issue 12, empty cart message.")
    assert check_say(answer["say"]) == []
    assert_no_code(steer, "devorg_say", answer)
    assert (shop / "log.json").read_text() == before
