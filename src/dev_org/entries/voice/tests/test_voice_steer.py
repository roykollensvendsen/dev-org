"""Steer by voice: answer, say and loop behind a spoken yes (VOICE-R16 to R22).

These play the dialogues of the voice page against a copy of the
reference fixture: step one reads back and changes nothing, a clear
yes alone leads to step two, and step two calls the same tool with
only the code. Every refusal row carries its one step (VOICE-R33),
and nothing in the decide class is done by voice (VOICE-R21).
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import re
import shutil
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.plugin import VoicePlugin
from dev_org.entries.voice.say import SIMULATED_PREFIX, build_say, check_say
from dev_org.entries.voice.steer import SEEN_TIMEOUT_SECONDS, SteerService

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"
MANIFEST = ROOT / "plugins" / "devorg" / "manifest.json"
NOW = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)
ANSWER_TEXT = "Use the card provider's own invoice product."
SAY_TEXT = "Keep the currency symbol in front of the amount."


def fresh(
    tmp_path: pathlib.Path,
    *,
    variant: str | None = None,
    clock: datetime | None = None,
    **steer_kwargs: Any,
) -> tuple[SteerService, LookService, pathlib.Path]:
    """A steer service over a copied fixture, with its own state folder."""
    shop = tmp_path / "shop"
    if not shop.exists():
        shutil.copytree(FIXTURE, shop)
    service = LookService(
        fixture_dir=shop,
        variant=variant,
        clock=clock,
        state_dir=tmp_path / "state",
        simulated=True,
    )
    return SteerService(service, **steer_kwargs), service, shop


def say_of(answer: dict[str, Any]) -> str:
    """The say without its simulate prefix, as the page shows it."""
    return answer["say"].removeprefix(SIMULATED_PREFIX)


def assert_rules(answer: dict[str, Any]) -> None:
    """One answer rebuilt from its fields, within every spoken limit."""
    assert answer["schema"] == "dev-org.voice.v1"
    assert answer["simulated"] is True
    assert check_say(answer["say"]) == [], answer["say"]
    rebuilt = build_say({key: value for key, value in answer.items() if key != "say"})
    assert rebuilt == answer["say"]


def is_clear_yes(spoken: str) -> bool:
    """The assistant's ear: a clear yes, and nothing with a "but" in it."""
    words = re.findall(r"[a-z']+", spoken.lower())
    if not words or words[0] != "yes" or "but" in words or "?" in spoken:
        return False
    return len(words) <= 4


def confirm(steer: SteerService, step_one: dict[str, Any], spoken: str) -> dict[str, Any] | None:
    """Play the assistant: only a clear yes leads to step two."""
    if not is_clear_yes(spoken):
        return None
    return steer.call(step_one["confirm_with"], {"code": step_one["code"]})


def log_events(shop: pathlib.Path) -> list[dict[str, Any]]:
    """The fixture log as it stands on disk."""
    return json.loads((shop / "log.json").read_text())["events"]


def test_answering_a_question_reads_back_then_sends_on_a_clear_yes(tmp_path: pathlib.Path) -> None:
    """VOICE-E5: the read-back, the yes, and the answer in the log."""
    steer, _service, shop = fresh(tmp_path)
    before = (shop / "log.json").read_text()
    step_one = steer.call("devorg_answer", {"issue": 15, "text": ANSWER_TEXT})
    assert_rules(step_one)
    assert step_one["outcome"] == "needs_yes"
    assert step_one["reason"] is None
    assert re.fullmatch(r"[a-z0-9]{24}", step_one["code"])
    assert step_one["confirm_with"] == "devorg_answer"
    assert step_one["expires_in"] == 120
    assert step_one["data"]["action"] == "answer"
    assert step_one["data"]["issue"] == 15
    assert step_one["data"]["text"] == ANSWER_TEXT
    assert say_of(step_one) == (
        "Issue 15, card or invoice, has waited 41 minutes for your answer. "
        "It asked: \"Which payment provider should invoices use: the card provider's own "
        'invoice product, or a separate one?" '
        f'You said: "{ANSWER_TEXT}" '
        "Do you want me to send that answer to issue 15?"
    )
    assert (shop / "log.json").read_text() == before

    step_two = confirm(steer, step_one, "Yes.")
    assert step_two is not None
    assert_rules(step_two)
    assert step_two["outcome"] == "ok"
    assert step_two["data"]["event"] == "operator.answered"
    assert step_two["data"]["via"] == "voice"
    assert step_two["data"]["issue"] == 15
    assert step_two["data"]["seen"] is True
    assert step_two["data"]["needs_you_count"] == 1
    assert say_of(step_two) == (
        "Your answer is sent to issue 15, card or invoice. "
        "It no longer needs you: it is ready, and next to be picked. "
        "1 thing still needs you: issue 16, orders export, is partial and must be split."
    )
    events = [event for event in log_events(shop) if event.get("name") == "operator.answered"]
    assert len(events) == 1
    assert events[0]["via"] == "voice"
    assert events[0]["text"] == ANSWER_TEXT
    board = json.loads((shop / "board.json").read_text())
    answered = next(issue for issue in board["issues"] if issue["issue"] == 15)
    assert answered["state"] == "ready"
    assert answered["needs"] is None


def test_no_yes_sends_nothing_however_it_is_worded(tmp_path: pathlib.Path) -> None:
    """VOICE-R17: "yes, but", a new question, another number, silence: all no."""
    steer, _service, shop = fresh(tmp_path)
    before = (shop / "log.json").read_text()
    for spoken in ("Yes, but wait for the other one.", "How far has it got?", "Thirteen.", ""):
        step_one = steer.call("devorg_answer", {"issue": 15, "text": ANSWER_TEXT})
        assert step_one["outcome"] == "needs_yes"
        assert confirm(steer, step_one, spoken) is None
        assert (shop / "log.json").read_text() == before


def test_saying_words_to_a_running_delivery_reads_back_then_sends(tmp_path: pathlib.Path) -> None:
    """VOICE-E8: the words are read back whole, then sent on a yes."""
    steer, _service, shop = fresh(tmp_path)
    before = (shop / "log.json").read_text()
    step_one = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    assert_rules(step_one)
    assert step_one["outcome"] == "needs_yes"
    assert step_one["confirm_with"] == "devorg_say"
    assert say_of(step_one) == (
        "Issue 13, two-decimal prices, is running: attempt 1, last seen 20 seconds ago. "
        f'You said: "{SAY_TEXT}" '
        "Do you want me to send those words to issue 13?"
    )
    assert (shop / "log.json").read_text() == before
    step_two = confirm(steer, step_one, "Yes, send it.")
    assert step_two is not None
    assert_rules(step_two)
    assert step_two["outcome"] == "ok"
    assert step_two["data"]["event"] == "operator.said"
    assert say_of(step_two) == (
        "Your words reached issue 13, two-decimal prices: its session has them. It does not need you."
    )
    events = [event for event in log_events(shop) if event.get("name") == "operator.said"]
    assert len(events) == 1
    assert events[0]["via"] == "voice"
    assert events[0]["text"] == SAY_TEXT


def test_a_misheard_number_is_refused_with_what_runs_and_no_near_guess(tmp_path: pathlib.Path) -> None:
    """VOICE-E13: thirty is refused whole; a non-yes afterwards sends nothing."""
    steer, service, shop = fresh(tmp_path)
    refused = steer.call("devorg_say", {"issue": 30, "text": SAY_TEXT})
    assert_rules(refused)
    assert refused["outcome"] == "refused"
    assert refused["reason"] == "no_such_issue"
    assert say_of(refused) == (
        "There is no issue 30 in this project. Nothing was sent. Running now: issue 13, two-decimal prices."
    )
    assert "code" not in refused
    step_one = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    assert step_one["outcome"] == "needs_yes"
    assert confirm(steer, step_one, "Hmm, wait. How far has it got?") is None
    assert all(event.get("name") != "operator.said" for event in log_events(shop))
    delivery = service.call("devorg_delivery", {"issue": 13})
    assert delivery["outcome"] == "ok"


def test_the_code_lifecycle_through_the_tools(tmp_path: pathlib.Path) -> None:
    """One open code: same call, same code; another cancels; used and late named."""
    steer, service, _shop = fresh(tmp_path, clock=NOW)
    first = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    service.clock = NOW + timedelta(seconds=30)
    again = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    assert again["code"] == first["code"]
    assert again["expires_in"] == 90

    other = steer.call("devorg_answer", {"issue": 15, "text": ANSWER_TEXT})
    assert other["code"] != first["code"]
    cancelled = steer.call("devorg_say", {"code": first["code"]})
    assert cancelled["outcome"] == "refused"
    assert cancelled["reason"] == "code_unknown"

    done = confirm(steer, other, "Yes.")
    assert done is not None
    assert done["outcome"] == "ok"
    reused = steer.call("devorg_answer", {"code": other["code"]})
    assert reused["outcome"] == "nothing"
    assert reused["reason"] == "code_used"

    never = steer.call("devorg_say", {"code": "z" * 24})
    assert never["outcome"] == "refused"
    assert never["reason"] == "code_unknown"

    service.clock = NOW + timedelta(seconds=31)
    late_question = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    service.clock = NOW + timedelta(seconds=31 + 121)
    late = steer.call("devorg_say", {"code": late_question["code"]})
    assert late["outcome"] == "refused"
    assert late["reason"] == "code_expired"
    assert say_of(late) == (
        "That yes came too late: the question ran out after 2 minutes. Nothing was changed. Ask me again."
    )

    restarted_shop = tmp_path / "shop"
    restarted = SteerService(
        LookService(
            fixture_dir=restarted_shop,
            clock=NOW + timedelta(seconds=40),
            state_dir=tmp_path / "state",
            simulated=True,
        )
    )
    lost = restarted.call("devorg_say", {"code": late_question["code"]})
    assert lost["reason"] == "code_unknown"


def test_step_two_reads_the_state_again_and_refuses_what_changed(tmp_path: pathlib.Path) -> None:
    """VOICE-R19 and the `changed` row: the delivery opened its pull request."""
    steer, _service, shop = fresh(tmp_path)
    step_one = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    board = json.loads((shop / "board.json").read_text())
    for issue in board["issues"]:
        if issue["issue"] == 13:
            issue["state"] = "checking"
    (shop / "board.json").write_text(json.dumps(board, indent=2) + "\n")
    refused = confirm(steer, step_one, "Yes, send it.")
    assert refused is not None
    assert_rules(refused)
    assert refused["outcome"] == "refused"
    assert refused["reason"] == "changed"
    assert say_of(refused) == (
        "Issue 13, two-decimal prices, is no longer running: it is checking now. "
        "Your words were not sent. If they still matter, let me pass them to dev-org's lead."
    )
    assert all(event.get("name") != "operator.said" for event in log_events(shop))


def test_step_two_waits_and_reports_sent_when_the_effect_is_not_seen(tmp_path: pathlib.Path) -> None:
    """The `not_seen` row: sent after a yes, not yet seen within the wait."""
    steer, _service, _shop = fresh(tmp_path, seen_timeout=0.2, poll_interval=0.05)
    steer.apply_effect = lambda **_kwargs: None  # type: ignore[method-assign]
    step_one = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    sent = confirm(steer, step_one, "Yes, send it.")
    assert sent is not None
    assert_rules(sent)
    assert sent["outcome"] == "sent"
    assert sent["reason"] == "not_seen"
    assert sent["data"]["seen"] is False
    assert say_of(sent) == (
        "Your words are on their way to issue 13, two-decimal prices. I have not seen them arrive yet."
    )


def test_a_code_is_spent_only_on_the_tool_that_gave_it(tmp_path: pathlib.Path) -> None:
    """An answer code handed to `devorg_say` opens nothing, and stays open."""
    steer, _service, _shop = fresh(tmp_path)
    step_one = steer.call("devorg_answer", {"issue": 15, "text": ANSWER_TEXT})
    wrong = steer.call("devorg_say", {"code": step_one["code"]})
    assert wrong["outcome"] == "refused"
    assert wrong["reason"] == "code_unknown"
    done = confirm(steer, step_one, "Yes.")
    assert done is not None
    assert done["outcome"] == "ok"


def test_the_loop_stop_and_start_dialogues(tmp_path: pathlib.Path) -> None:
    """VOICE-E15: already there, stop behind a yes, stop again."""
    steer, _service, shop = fresh(tmp_path)
    already = steer.call("devorg_loop", {"action": "start"})
    assert_rules(already)
    assert already["outcome"] == "nothing"
    assert say_of(already) == "The loop is already running. Nothing was changed."

    step_one = steer.call("devorg_loop", {"action": "stop"})
    assert_rules(step_one)
    assert step_one["outcome"] == "needs_yes"
    assert step_one["confirm_with"] == "devorg_loop"
    assert say_of(step_one) == (
        "The loop is running 1 delivery: issue 13, two-decimal prices, and "
        "1 pull request waits for checks. If I stop the loop, issue 13 goes on "
        "until its pull request opens, nothing new starts, and "
        "nothing merges. Do you want me to stop the loop?"
    )
    loop_before = (shop / "loop.json").read_text()
    assert json.loads(loop_before)["state"] == "running"

    step_two = confirm(steer, step_one, "Yes.")
    assert step_two is not None
    assert_rules(step_two)
    assert step_two["outcome"] == "ok"
    assert step_two["data"]["event"] == "loop.stopped"
    assert step_two["data"]["via"] == "voice"
    assert say_of(step_two) == (
        "The loop is stopped, as you asked: nothing new starts and nothing merges. "
        "Issue 13, two-decimal prices, runs on after the stop, until its pull request opens."
    )
    assert json.loads((shop / "loop.json").read_text())["state"] == "stopped"
    events = [event for event in log_events(shop) if event.get("name") == "loop.stopped"]
    assert len(events) == 1
    assert events[0]["via"] == "voice"

    again = steer.call("devorg_loop", {"action": "stop"})
    assert again["outcome"] == "nothing"
    assert say_of(again) == (
        "The loop is already stopped. Issue 13, two-decimal prices, runs on after "
        "the stop, until its pull request opens. Nothing was changed."
    )


def test_starting_a_stopped_loop_reads_back_who_stopped_it(tmp_path: pathlib.Path) -> None:
    """VOICE-E20: stopped by voice, started again behind a yes."""
    steer, service, _shop = fresh(tmp_path / "stopped", variant="loop-stopped")
    step_one = steer.call("devorg_loop", {"action": "start"})
    assert_rules(step_one)
    assert step_one["outcome"] == "needs_yes"
    assert say_of(step_one) == (
        "The loop is stopped: you stopped it 4 minutes ago. "
        "1 issue is ready: issue 17, delivery date email. "
        "Do you want me to start the loop?"
    )
    step_two = confirm(steer, step_one, "Yes.")
    assert step_two is not None
    assert step_two["outcome"] == "ok"
    assert step_two["data"]["event"] == "loop.started"
    assert say_of(step_two) == (
        "The loop is running again. It looks at the board every minute, "
        "and issue 17, delivery date email, is next."
    )
    status = service.call("devorg_status", {})
    assert status["data"]["loop"]["state"] == "running"


def test_starting_a_paused_loop_resumes_it_and_names_the_cause(tmp_path: pathlib.Path) -> None:
    """VOICE-R22: `start` on a paused loop resumes it (`loop.resumed`)."""
    steer, _service, shop = fresh(tmp_path / "paused", variant="no-credit")
    step_one = steer.call("devorg_loop", {"action": "start"})
    assert step_one["outcome"] == "needs_yes"
    assert "The model provider refused 50 seconds ago: no credit left." in say_of(step_one)
    step_two = confirm(steer, step_one, "Yes.")
    assert step_two is not None
    assert step_two["data"]["event"] == "loop.resumed"
    events = [event for event in log_events(shop) if event.get("name") == "loop.resumed"]
    assert len(events) == 1
    assert events[0]["via"] == "voice"


@pytest.mark.parametrize(
    ("tool", "args", "outcome", "reason", "say"),
    [
        (
            "devorg_answer",
            {"issue": 13, "text": "Yes."},
            "refused",
            "no_question",
            (
                "Issue 13, two-decimal prices, has no question waiting. Nothing was sent. "
                "A question waits on issue 15, card or invoice."
            ),
        ),
        (
            "devorg_say",
            {"issue": 15, "text": "Use the card provider."},
            "refused",
            "not_running",
            (
                "Nothing is running on issue 15, card or invoice, so nobody would hear that. "
                "It needs you: it asked a question. Nothing was sent. "
                "Running now: issue 13, two-decimal prices."
            ),
        ),
        (
            "devorg_say",
            {"issue": 13, "text": ""},
            "bad_input",
            "text_empty",
            "I got no words to send. Nothing was sent. Say the words again.",
        ),
        (
            "devorg_say",
            {"issue": 13, "text": "x" * 161},
            "bad_input",
            "text_too_long",
            (
                "That is too long to read back to you. Nothing was sent. "
                "Say it in one or two sentences, or let me pass it to dev-org's lead."
            ),
        ),
        (
            "devorg_loop",
            {"action": "pause"},
            "bad_input",
            "bad_input",
            "I can only start or stop the loop. Nothing was done. Say start or stop.",
        ),
        (
            "devorg_answer",
            {"issue": 16, "text": "Split it."},
            "not_allowed",
            "decide_class",
            (
                "Issue 16, orders export, waits for an approval, not an answer. "
                "Approving is not done by voice. Nothing was sent. "
                "At a terminal: dev-org approve 16."
            ),
        ),
        (
            "devorg_answer",
            {"issue": 30, "text": "Use the card provider."},
            "refused",
            "no_such_issue",
            (
                "There is no issue 30 in this project. Nothing was sent. "
                "A question waits on issue 15, card or invoice."
            ),
        ),
    ],
)
def test_every_refusal_row_carries_its_one_step(  # noqa: PLR0913, PLR0917 - one field per refusal row
    tmp_path: pathlib.Path, tool: str, args: dict[str, Any], outcome: str, reason: str, say: str
) -> None:
    """The refusal table: wrong state, wrong words, and the decide class."""
    steer, _service, shop = fresh(tmp_path)
    before = (shop / "log.json").read_text()
    answer = steer.call(tool, args)
    assert_rules(answer)
    assert answer["outcome"] == outcome
    assert answer["reason"] == reason
    assert say_of(answer) == say
    assert "code" not in answer
    assert (shop / "log.json").read_text() == before


def test_a_step_two_the_bridge_does_not_mark_is_refused_as_not_voice(tmp_path: pathlib.Path) -> None:
    """OD-VOICE-6: unmarked, the yes is not carried out and sends nothing."""
    steer, _service, shop = fresh(tmp_path, voice_marked=False)
    before = (shop / "log.json").read_text()
    step_one = steer.call("devorg_answer", {"issue": 15, "text": ANSWER_TEXT})
    assert step_one["outcome"] == "needs_yes"
    refused = steer.call("devorg_answer", {"code": step_one["code"]})
    assert_rules(refused)
    assert refused["outcome"] == "not_allowed"
    assert refused["reason"] == "not_voice"
    assert say_of(refused) == (
        "The voice bridge cannot take a yes for dev-org yet. Nothing was sent. "
        f'At a terminal: dev-org answer 15 "{ANSWER_TEXT}"'
    )
    assert (shop / "log.json").read_text() == before
    steer.voice_marked = True
    done = steer.call("devorg_answer", {"code": step_one["code"]})
    assert done["outcome"] == "ok"


def test_no_steer_tool_returns_a_code_while_the_log_cannot_be_read(tmp_path: pathlib.Path) -> None:
    """VOICE-R29 and VOICE-E18: log down means nothing is sent."""
    steer, _service, _shop = fresh(tmp_path, variant="log-down")
    answer = steer.call("devorg_say", {"issue": 13, "text": "Stop."})
    assert answer["outcome"] == "unreachable"
    assert answer["reason"] == "log"
    assert "code" not in answer
    assert say_of(answer) == (
        "I cannot read dev-org's log, so I will not send anything now. "
        "Nothing was sent. Ask me again when the log is back."
    )


def test_nothing_in_the_decide_class_is_done_by_voice(tmp_path: pathlib.Path) -> None:
    """VOICE-R21: no tool approves, merges or stops one delivery; the terminal is named."""
    steer, service, _shop = fresh(tmp_path)
    split = service.call("devorg_needs_me", {"issue": 16})
    assert split["data"]["items"][0]["by_voice"] is False
    assert split["data"]["items"][0]["answer_with"] == "dev-org approve 16"
    assert "dev-org approve 16" in build_say(split)
    running = service.call("devorg_needs_me", {"issue": 13})
    assert running["outcome"] == "nothing"
    assert "dev-org stop 13" in build_say(running)
    refused = steer.call("devorg_answer", {"issue": 16, "text": "Split it."})
    assert refused["reason"] == "decide_class"
    assert "code" not in refused


def test_an_ambiguous_it_asks_which_issue_naming_each_by_number_and_name(tmp_path: pathlib.Path) -> None:
    """VOICE-R36 and VOICE-E25: status first, then ask which, never guess."""
    steer, service, _shop = fresh(tmp_path, variant="checks-red")
    status = service.call("devorg_status", {})
    running = status["data"]["running"]["issues"]
    assert [issue["issue"] for issue in running] == [13, 12]
    asked = (
        "Which issue do you mean: "
        + " or ".join(f"issue {issue['issue']}, {issue['short_name']}" for issue in running)
        + "?"
    )
    assert "issue 13, two-decimal prices" in asked
    assert "issue 12, empty cart message" in asked

    no_number = steer.call("devorg_say", {"text": SAY_TEXT})
    assert no_number["outcome"] == "bad_input"
    assert say_of(no_number) == (
        "I got no issue number I can use. Nothing was sent. "
        "Which issue do you mean: issue 13, two-decimal prices, or issue 12, empty cart message?"
    )
    step_one = steer.call("devorg_say", {"issue": 13, "text": SAY_TEXT})
    assert step_one["outcome"] == "needs_yes"
    assert say_of(step_one) == (
        "Issue 13, two-decimal prices, is running: attempt 1, last seen 20 seconds ago. "
        f'You said: "{SAY_TEXT}" '
        "Do you want me to send those words to issue 13?"
    )


def test_a_long_worker_question_is_left_out_but_the_operators_words_never_cut(
    tmp_path: pathlib.Path,
) -> None:
    """VOICE-R16: the read-back drops the worker's question before the words."""
    steer, _service, shop = fresh(tmp_path)
    board = json.loads((shop / "board.json").read_text())
    for issue in board["issues"]:
        if issue["issue"] == 15:
            issue["needs"]["asks"] = " ".join(["word"] * 80)
    (shop / "board.json").write_text(json.dumps(board, indent=2) + "\n")
    long_words = " ".join(["please"] * 20)
    step_one = steer.call("devorg_answer", {"issue": 15, "text": long_words})
    assert_rules(step_one)
    assert step_one["outcome"] == "needs_yes"
    say = say_of(step_one)
    assert f'"{long_words}"' in say
    assert "word word" not in say


def test_text_of_exactly_160_characters_is_read_back_whole(tmp_path: pathlib.Path) -> None:
    """The limit is inclusive: 160 fits, and the quote is never cut."""
    steer, _service, _shop = fresh(tmp_path)
    text = "a" * 160
    step_one = steer.call("devorg_say", {"issue": 13, "text": text})
    assert step_one["outcome"] == "needs_yes"
    assert f'"{text}"' in say_of(step_one)


def _params(tmp_path: pathlib.Path, shop: pathlib.Path) -> StdioServerParameters:
    """The server parameters the manifest gives, over a copied fixture."""
    manifest = json.loads(MANIFEST.read_text())
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return StdioServerParameters(
        command=manifest["command"],
        args=[
            *manifest["args"],
            "--simulate",
            "--fixture",
            str(shop),
            "--state-dir",
            str(tmp_path / "state"),
        ],
        env=env,
        cwd=str(ROOT),
    )


async def _play_dialogue(tmp_path: pathlib.Path, shop: pathlib.Path) -> list[dict[str, Any]]:
    """Play E5 over the plug-in's own stdio, as the bridge does."""
    async with (
        stdio_client(_params(tmp_path, shop)) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        answers: list[dict[str, Any]] = []
        first = await session.call_tool("devorg_answer", {"issue": 15, "text": ANSWER_TEXT})
        assert first.is_error is False
        step_one = first.structured_content or json.loads(first.content[0].text)
        answers.append(step_one)
        second = await session.call_tool("devorg_answer", {"code": step_one["code"]})
        assert second.is_error is False
        answers.append(second.structured_content or json.loads(second.content[0].text))
        return answers


def test_the_plugin_plays_the_answer_dialogue_over_stdio(tmp_path: pathlib.Path) -> None:
    """VOICE-E5 through the manifest: step one, then the code alone."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    before = (shop / "log.json").read_text()
    step_one, step_two = anyio.run(lambda: _play_dialogue(tmp_path, shop))
    # Step one changed nothing; the log grew only at step two. The copy the
    # plug-in wrote is not the tracked fixture.
    assert step_one["outcome"] == "needs_yes"
    assert step_one["confirm_with"] == "devorg_answer"
    assert_rules(step_one)
    assert step_two["outcome"] == "ok"
    assert_rules(step_two)
    assert json.loads((shop / "log.json").read_text()) != json.loads(before)
    assert say_of(step_two).startswith("Your answer is sent to issue 15, card or invoice.")


def test_a_fresh_fixture_is_unchanged_by_step_one_alone(tmp_path: pathlib.Path) -> None:
    """A copy used only for step ones matches the tracked fixture file for file."""
    steer, _service, shop = fresh(tmp_path)
    for tool, args in (
        ("devorg_answer", {"issue": 15, "text": ANSWER_TEXT}),
        ("devorg_say", {"issue": 13, "text": SAY_TEXT}),
        ("devorg_loop", {"action": "stop"}),
    ):
        assert steer.call(tool, args)["outcome"] == "needs_yes"
    for name in ("log.json", "board.json", "loop.json"):
        assert (shop / name).read_text() == (FIXTURE / name).read_text()
    copied = copy.deepcopy(log_events(shop))
    assert copied == log_events(FIXTURE)


# -- VOICE-R19 through the plug-in: read again, wait for the log, mark the voice --


def _plugin(tmp_path: pathlib.Path, **steer_kwargs: Any) -> tuple[VoicePlugin, SteerService, pathlib.Path]:
    """The plug-in the bridge talks to, over a copied fixture."""
    steer, service, shop = fresh(tmp_path, **steer_kwargs)
    return VoicePlugin(service, steer_service=steer), steer, shop


def _set_issue(shop: pathlib.Path, number: int, **fields: Any) -> None:
    """Change one issue on the board file, as dev-org would between two calls."""
    board = json.loads((shop / "board.json").read_text())
    for issue in board["issues"]:
        if issue["issue"] == number:
            issue.update(fields)
    (shop / "board.json").write_text(json.dumps(board, indent=2) + "\n")


def _delay_effect(steer: SteerService, seconds: float) -> list[threading.Timer]:
    """Let the yes reach the log only after a delay, as a slow writer would."""
    timers: list[threading.Timer] = []
    original = steer.apply_effect

    def late(**kwargs: Any) -> None:
        timer = threading.Timer(seconds, lambda: original(**kwargs))
        timers.append(timer)
        timer.start()

    steer.apply_effect = late  # type: ignore[method-assign]
    return timers


def test_a_yes_to_a_question_answered_meanwhile_changes_nothing(tmp_path: pathlib.Path) -> None:
    """Criterion 1: the question went away before the yes, so nothing is sent."""
    plugin, _steer, shop = _plugin(tmp_path)
    step_one = plugin.answer(issue=15, text=ANSWER_TEXT)
    assert step_one["outcome"] == "needs_yes"
    _set_issue(shop, 15, state="ready", needs=None)
    board_before = (shop / "board.json").read_text()
    log_before = (shop / "log.json").read_text()
    refused = plugin.answer(code=step_one["code"])
    assert_rules(refused)
    assert (refused["outcome"], refused["reason"]) == ("refused", "changed")
    assert refused["data"]["state_after"] == "ready"
    assert say_of(refused) == (
        "Issue 15, card or invoice, no longer waits for an answer: it is ready now. "
        "Your answer was not sent. Tell me again what you want done."
    )
    assert (shop / "log.json").read_text() == log_before
    assert (shop / "board.json").read_text() == board_before


def test_the_plugin_waits_five_seconds_for_the_effect_by_default(tmp_path: pathlib.Path) -> None:
    """Criterion 2: the wait the bridge gets is the page's five seconds."""
    _steer, service, _shop = fresh(tmp_path)
    plugin = VoicePlugin(service)
    assert plugin.steer_service is not None
    assert plugin.steer_service.seen_timeout == SEEN_TIMEOUT_SECONDS == 5.0


def test_an_effect_that_shows_inside_the_wait_is_ok(tmp_path: pathlib.Path) -> None:
    """Criterion 2: the log entry arrives late but within the wait, so `ok`."""
    plugin, steer, shop = _plugin(tmp_path, seen_timeout=2.0, poll_interval=0.05)
    timers = _delay_effect(steer, 0.3)
    step_one = plugin.say(issue=13, text=SAY_TEXT)
    done = plugin.say(code=step_one["code"])
    for timer in timers:
        timer.join()
    assert_rules(done)
    assert (done["outcome"], done["reason"]) == ("ok", None)
    assert done["data"]["seen"] is True
    assert [event.get("name") for event in log_events(shop)].count("operator.said") == 1


def test_an_effect_later_than_the_wait_is_sent_and_not_seen(tmp_path: pathlib.Path) -> None:
    """Criterion 2: the log entry comes after the wait, so `sent` with `not_seen`."""
    plugin, steer, shop = _plugin(tmp_path, seen_timeout=0.2, poll_interval=0.05)
    timers = _delay_effect(steer, 0.6)
    step_one = plugin.say(issue=13, text=SAY_TEXT)
    sent = plugin.say(code=step_one["code"])
    for timer in timers:
        timer.join()
    assert_rules(sent)
    assert (sent["outcome"], sent["reason"]) == ("sent", "not_seen")
    assert sent["data"]["seen"] is False
    assert [event.get("name") for event in log_events(shop)].count("operator.said") == 1


@pytest.mark.parametrize(
    ("tool", "args", "name"),
    [
        ("answer", {"issue": 15, "text": ANSWER_TEXT}, "operator.answered"),
        ("say", {"issue": 13, "text": SAY_TEXT}, "operator.said"),
        ("loop", {"action": "stop"}, "loop.stopped"),
    ],
)
def test_the_log_event_of_a_yes_is_marked_as_made_by_voice(
    tmp_path: pathlib.Path, tool: str, args: dict[str, Any], name: str
) -> None:
    """Criterion 3: every steer tool's step two logs its event `via: voice`."""
    plugin, _steer, shop = _plugin(tmp_path)
    call = getattr(plugin, tool)
    step_one = call(**args)
    done = call(code=step_one["code"])
    assert done["outcome"] == "ok"
    made = [event for event in log_events(shop) if event.get("name") == name]
    assert len(made) == 1
    assert made[0]["via"] == "voice"
