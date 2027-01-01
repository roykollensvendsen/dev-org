"""A loop paused for lack of credit or a refused key is the last item of ``dev-org status`` (CLI-R12).

Nothing else starts until the owner acts on it, so it stands after the stalled
pull requests and the refused deliveries. It is named ``loop``, says what the
provider refused, and ends with the command that starts the loop again. Like
every item that waits on the owner, it stays until it is answered.
"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from tests.test_cli_status import NOW, _needs_block, _run_status, _stall_row, _write_trace, story_env

from dev_org.entries.cli import cli_view
from dev_org.entries.commands import status as status_module
from dev_org.service import settings

__all__ = ["story_env"]

WORDS = {
    "no_credit": "Error code: 402 - Your credit balance is too low to access the API",
    "no_access": "Error code: 401 - invalid x-api-key",
}
TITLES = {
    "no_credit": "? loop No credit at the model provider",
    "no_access": "? loop The model provider refuses the key",
}


def _pause(reason: str, **extra: object) -> dict[str, object]:
    """The pause the loop writes when the provider refuses, 41 minutes before the story's moment."""
    payload = {"reason": reason, "error": WORDS.get(reason, "limit"), "resumes": None, "asks": "act", **extra}
    paused_at = (NOW - timedelta(minutes=41)).isoformat()
    return {"event_type": "loop.paused", "occurred_at": paused_at, "payload": payload}


def _refused_delivery() -> dict[str, object]:
    """A delivery that was refused after the pause began, with its cause and next step."""
    payload = {
        "external_id": "GH-17",
        "error": "no board access",
        "why": "the token is old",
        "next": "log in",
    }
    refused_at = (NOW - timedelta(minutes=5)).isoformat()
    return {"event_type": "loop.failed", "occurred_at": refused_at, "payload": payload}


def _write_all(reason: str) -> None:
    """A trace with the pause first, then an open stall and a refused delivery."""
    _write_trace(_pause(reason), _stall_row("flow.stalled", "PR #40"), _refused_delivery())


def _loop_item(lines: list[str]) -> list[str]:
    """The lines from the ``loop`` item to the end of the view."""
    return lines[next(i for i, line in enumerate(lines) if line.startswith("? loop ")) :]


@pytest.mark.parametrize("reason", ["no_credit", "no_access"])
def test_the_paused_loop_is_the_last_item_and_ends_with_its_command(
    reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """After the stall and the refused delivery, ``loop`` says the refusal and ends with the command."""
    _write_all(reason)
    lines = _run_status(capsys)
    block = _needs_block(lines)
    item = _loop_item(block)
    before = "\n".join(block[: -len(item)])
    assert "PR #40" in before
    assert "refused  #17: no board access" in before
    assert item[0] == TITLES[reason]
    assert item[1] == "  needs you: paused 41m ago"
    said = " ".join(line.strip() for line in item)
    assert f"the model provider refused ({reason}): {WORDS[reason]}" in said
    assert all(line.startswith("  ") for line in item[1:])
    assert item[-1] == "  dev-org start"
    assert all(len(line) <= 80 for line in lines)


@pytest.mark.parametrize("reason", ["no_credit", "no_access"])
def test_the_pause_is_counted_once_on_both_lines(reason: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Two issues, one stall and the pause make four, on line 1 and after NEEDS YOU."""
    _write_all(reason)
    lines = _run_status(capsys)
    assert lines[0] == "LOOP PAUSED: 4 need you"
    assert _needs_block(lines)[0] == "NEEDS YOU 4"
    assert sum("the model provider refused" in line for line in lines) == 1


def test_a_question_and_the_loop_item_are_still_listed_a_day_later(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing that waits on the owner lapses: a day on, both stand, and the pause is older."""
    _write_trace(_pause("no_credit"))
    today = _run_status(capsys)
    monkeypatch.setattr(status_module, "_now", lambda: NOW + timedelta(days=1))
    tomorrow = _run_status(capsys)
    for lines in (today, tomorrow):
        assert "NEEDS YOU 3" in lines
        assert '  dev-org answer 15 "<your answer>"' in _needs_block(lines)
        assert _loop_item(lines)[-1] == "  dev-org start"
    assert _loop_item(today)[1] == "  needs you: paused 41m ago"
    assert _loop_item(tomorrow)[1] == "  needs you: paused 24h ago"


def test_a_pause_that_ends_by_itself_is_no_loop_item(capsys: pytest.CaptureFixture[str]) -> None:
    """A limit that names its reset time needs no command, so it does not stand as ``loop``."""
    _write_trace(_pause("limit_reached", resumes=(NOW + timedelta(hours=3)).isoformat()))
    lines = _run_status(capsys)
    assert not [line for line in lines if line.startswith("? loop ")]
    assert "  dev-org start" not in lines


def test_a_resumed_loop_leaves_no_item(capsys: pytest.CaptureFixture[str]) -> None:
    """Once the loop runs again the item is gone, and the count with it."""
    _write_all("no_credit")
    resumed = {"event_type": "loop.resumed", "occurred_at": NOW.isoformat(), "payload": {}}
    with (settings.CONFIG_DIR / "follow.jsonl").open("a", encoding="utf-8") as trace:
        trace.write(json.dumps(resumed) + "\n")
    lines = _run_status(capsys)
    assert lines[0] == cli_view.needed_count(3)
    assert not [line for line in lines if line.startswith("? loop ")]
