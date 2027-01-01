"""A steer on an issue number that fits nothing names what would fit (VOICE-R20).

These play the say tool against a copy of the reference fixture where
issues 12 and 14 run and issue 13 is gone. A number between two running
issues is refused whole, both running issues are named, nothing is
written, and no refusal leaves a code a second step could spend
(VOICE-R33: every refusal ends with one step).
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


def twelve_and_fourteen_run(tmp_path: pathlib.Path) -> tuple[SteerService, pathlib.Path]:
    """A steer service over a fixture where issues 12 and 14 run and 13 is gone."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    board_path = shop / "board.json"
    board = json.loads(board_path.read_text())
    board["issues"] = [issue for issue in board["issues"] if issue["issue"] != 13]
    for issue in board["issues"]:
        if issue["issue"] in (12, 14):
            issue["state"] = "running"
    board_path.write_text(json.dumps(board, indent=2) + "\n")
    service = LookService(fixture_dir=shop, state_dir=tmp_path / "state", simulated=True)
    return SteerService(service), shop


def records_of(shop: pathlib.Path) -> dict[str, str]:
    """Every record file's text, to prove a refusal wrote nothing."""
    return {path.name: path.read_text() for path in sorted(shop.glob("*.json"))}


def say_of(answer: dict[str, Any]) -> str:
    """The say without its simulate prefix."""
    return str(answer["say"]).removeprefix(SIMULATED_PREFIX)


def assert_no_code(steer: SteerService, tool: str, answer: dict[str, Any]) -> None:
    """No code was given, none is open, and a guessed one acts on nothing."""
    assert "code" not in answer
    assert "confirm_with" not in answer
    assert "expires_in" not in answer
    assert steer.codes.open_code is None
    second = steer.call(tool, {"code": "ABCD"})
    assert second["outcome"] == "refused"
    assert second["reason"] == "code_unknown"


def test_issue_13_between_running_12_and_14_is_refused_naming_both(tmp_path: pathlib.Path) -> None:
    """Issue 13 sits between two running issues and is taken for neither."""
    steer, shop = twelve_and_fourteen_run(tmp_path)
    before = records_of(shop)
    answer = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    assert answer["outcome"] == "refused"
    assert answer["reason"] == "no_such_issue"
    assert answer["data"]["issue"] == 13
    assert sorted(item["issue"] for item in answer["data"]["running"]) == [12, 14]
    spoken = say_of(answer)
    assert spoken.startswith("There is no issue 13 in this project. Nothing was sent.")
    assert "issue 12" in spoken
    assert "issue 14" in spoken
    assert "issue 13," not in spoken
    assert check_say(answer["say"]) == []
    assert records_of(shop) == before


def test_issue_in_the_wrong_state_is_refused_with_its_state_and_one_step(tmp_path: pathlib.Path) -> None:
    """Issue 17 is ready, not running: the refusal says ready, then what would fit."""
    steer, shop = twelve_and_fourteen_run(tmp_path)
    before = records_of(shop)
    answer = steer.call("devorg_say", {"issue": 17, "text": "Stop."})
    assert answer["outcome"] == "refused"
    assert answer["reason"] == "not_running"
    assert answer["data"]["issue_object"]["state"] == "ready"
    spoken = say_of(answer)
    assert "It is ready." in spoken
    step = spoken.split("Nothing was sent. ", 1)[1]
    assert step.startswith("2 deliveries are running now: ")
    assert "issue 12" in step
    assert "issue 14" in step
    assert step.count(".") == 1
    assert step.endswith(".")
    assert check_say(answer["say"]) == []
    assert records_of(shop) == before


def test_no_refusal_hands_out_a_confirmation_code(tmp_path: pathlib.Path) -> None:
    """Neither refusal opens a code, so a guessed yes changes nothing."""
    steer, shop = twelve_and_fourteen_run(tmp_path)
    before = records_of(shop)
    for args in ({"issue": 13, "text": SAY_TEXT}, {"issue": 17, "text": "Stop."}):
        answer = steer.call("devorg_say", args)
        assert answer["outcome"] == "refused"
        assert_no_code(steer, "devorg_say", answer)
    assert records_of(shop) == before
