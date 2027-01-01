"""A voice steer's second step reads the state again (VOICE-R19).

Step two of a steer must not trust what step one saw. These tests change
the records between the read-back and the yes, delay the effect, or hide
it, and check what the confirmation does and says each time.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import threading
import time
from typing import Any

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import SIMULATED_PREFIX
from dev_org.entries.voice.steer import SEEN_TIMEOUT_SECONDS, SteerService

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"
ANSWER_TEXT = "Use the card provider's own invoice product."
SAY_TEXT = "Keep the currency symbol in front of the amount."


def fresh(tmp_path: pathlib.Path, **steer_kwargs: Any) -> tuple[SteerService, pathlib.Path]:
    """A steer service over a copy of the reference fixture."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    service = LookService(fixture_dir=shop, state_dir=tmp_path / "state", simulated=True)
    return SteerService(service, **steer_kwargs), shop


def confirm(steer: SteerService, step_one: dict[str, Any]) -> dict[str, Any]:
    """Step two: the same tool, called with only the code."""
    assert step_one["outcome"] == "needs_yes", step_one
    return steer.call(step_one["confirm_with"], {"code": step_one["code"]})


def said(answer: dict[str, Any]) -> str:
    """The spoken words without the simulate prefix."""
    return str(answer["say"]).removeprefix(SIMULATED_PREFIX)


def events_named(shop: pathlib.Path, name: str) -> list[dict[str, Any]]:
    """The log events on disk that carry one name."""
    events = json.loads((shop / "log.json").read_text())["events"]
    return [event for event in events if event.get("name") == name]


def set_issue(shop: pathlib.Path, number: int, **fields: Any) -> None:
    """Change one issue on the board file, as the loop would."""
    board = json.loads((shop / "board.json").read_text())
    for issue in board["issues"]:
        if issue["issue"] == number:
            issue.update(fields)
    (shop / "board.json").write_text(json.dumps(board, indent=2) + "\n")


def test_an_answer_whose_question_went_away_does_nothing_and_names_the_change(
    tmp_path: pathlib.Path,
) -> None:
    """Criterion 1: the question was settled elsewhere before the yes."""
    steer, shop = fresh(tmp_path)
    step_one = steer.call("devorg_answer", {"issue": 15, "text": ANSWER_TEXT})
    set_issue(shop, 15, state="running", needs=None)
    board_before = (shop / "board.json").read_text()

    refused = confirm(steer, step_one)

    assert refused["outcome"] == "refused"
    assert refused["reason"] == "changed"
    assert refused["data"]["state_after"] == "running"
    assert said(refused) == (
        "Issue 15, card or invoice, no longer waits for an answer: it is running now. "
        "Your answer was not sent. Tell me again what you want done."
    )
    assert events_named(shop, "operator.answered") == []
    assert (shop / "board.json").read_text() == board_before


def test_a_loop_stop_confirmed_after_the_loop_stopped_does_nothing(tmp_path: pathlib.Path) -> None:
    """Criterion 1, loop path: the loop stopped by itself before the yes."""
    steer, shop = fresh(tmp_path)
    step_one = steer.call("devorg_loop", {"action": "stop"})
    loop = json.loads((shop / "loop.json").read_text())
    loop["state"] = "stopped"
    (shop / "loop.json").write_text(json.dumps(loop, indent=2) + "\n")

    after = confirm(steer, step_one)

    assert after["outcome"] == "nothing"
    assert said(after).startswith("The loop is already stopped.")
    assert events_named(shop, "loop.stopped") == []


def _late_effect(steer: SteerService, delay: float) -> None:
    """Make the steer's effect reach the records only after ``delay`` seconds."""
    real = steer.apply_effect

    def later(**kwargs: Any) -> None:
        threading.Timer(delay, lambda: real(**kwargs)).start()

    steer.apply_effect = later  # type: ignore[method-assign]


def test_an_effect_that_shows_within_the_wait_answers_ok(tmp_path: pathlib.Path) -> None:
    """Criterion 2, seen: the event lands in the log while step two waits."""
    steer, shop = fresh(tmp_path, seen_timeout=3.0, poll_interval=0.05)
    _late_effect(steer, 0.3)
    step_one = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})

    started = time.monotonic()
    done = confirm(steer, step_one)

    assert time.monotonic() - started >= 0.3
    assert done["outcome"] == "ok"
    assert done["reason"] is None
    assert done["data"]["seen"] is True
    assert len(events_named(shop, "operator.said")) == 1


def test_an_effect_that_never_shows_answers_sent_not_seen(tmp_path: pathlib.Path) -> None:
    """Criterion 2, not seen: the wait runs out with no event in the log."""
    steer, shop = fresh(tmp_path, seen_timeout=0.2, poll_interval=0.05)
    steer.apply_effect = lambda **_kwargs: None  # type: ignore[method-assign]
    step_one = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})

    sent = confirm(steer, step_one)

    assert sent["outcome"] == "sent"
    assert sent["reason"] == "not_seen"
    assert sent["data"]["seen"] is False
    assert events_named(shop, "operator.said") == []


def test_step_two_waits_five_seconds_by_default(tmp_path: pathlib.Path) -> None:
    """Criterion 2, the limit: five seconds unless a test shortens it."""
    steer, _shop = fresh(tmp_path)
    assert SEEN_TIMEOUT_SECONDS == 5.0
    assert steer.seen_timeout == SEEN_TIMEOUT_SECONDS


def _one_event(shop: pathlib.Path, name: str) -> dict[str, Any]:
    """The single log event with this name."""
    found = events_named(shop, name)
    assert len(found) == 1, found
    return found[0]


def test_every_event_a_voice_steer_writes_is_marked_as_made_by_voice(tmp_path: pathlib.Path) -> None:
    """Criterion 3: answer, say and loop stop each log ``via: voice``."""
    steer, shop = fresh(tmp_path)
    calls: list[tuple[str, dict[str, Any], str]] = [
        ("devorg_answer", {"issue": 15, "text": ANSWER_TEXT}, "operator.answered"),
        ("devorg_say", {"issue": 13, "text": SAY_TEXT}, "operator.said"),
        ("devorg_loop", {"action": "stop"}, "loop.stopped"),
    ]
    for tool, args, name in calls:
        done = confirm(steer, steer.call(tool, args))
        assert done["outcome"] == "ok", done
        assert done["data"]["via"] == "voice"
        assert _one_event(shop, name)["via"] == "voice"
