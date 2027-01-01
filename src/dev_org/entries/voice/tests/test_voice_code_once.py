"""A spoken yes works once, for 120 seconds, for its question and token (VOICE-R18).

These play step one and step two of `devorg_say` against a copy of the
reference fixture, with a fake clock, and count the log events a yes
writes: a late, repeated, foreign or misdirected yes writes none, and
each refusal ends with a step to ask again (VOICE-R33).
"""

from __future__ import annotations

import json
import pathlib
import shutil
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.entries.voice import plugin as plugin_module
from dev_org.entries.voice.codes import CodeStore
from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.steer import SteerService

if TYPE_CHECKING:
    import pytest

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"
NOW = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)
SAY_TEXT = "Keep the currency symbol in front of the amount."
ASK = {"issue": 13, "text": SAY_TEXT}


class SilentServer:
    """A server that ends at once instead of reading standard input."""

    async def run_stdio_async(self) -> None:
        """Serve nothing."""


class Caller:
    """The token the plug-in reads at each call, changed by the test."""

    def __init__(self, held: str | None = "first") -> None:
        """Start as the caller holding ``held``."""
        self.held = held

    def __call__(self) -> str | None:
        """The token behind this call."""
        return self.held


def fresh(
    tmp_path: pathlib.Path, caller: Caller | None = None
) -> tuple[SteerService, LookService, pathlib.Path]:
    """A steer service over a copied fixture, its clock stopped at NOW."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    service = LookService(fixture_dir=shop, clock=NOW, state_dir=tmp_path / "state", simulated=True)
    steer = SteerService(service, codes=CodeStore(holder=caller), seen_timeout=0.0)
    return steer, service, shop


def said_events(shop: pathlib.Path) -> list[dict[str, Any]]:
    """The events in the log that a voice yes to say something wrote."""
    events = json.loads((shop / "log.json").read_text()).get("events") or []
    return [event for event in events if event.get("name") == "operator.said" and event.get("via") == "voice"]


def yes_after(steer: SteerService, service: LookService, seconds: int) -> dict[str, Any]:
    """Ask at NOW, then say yes ``seconds`` later."""
    service.clock = NOW
    step_one = steer.call("devorg_say", ASK)
    service.clock = NOW + timedelta(seconds=seconds)
    return steer.call("devorg_say", {"code": step_one["code"]})


def test_a_yes_at_119_seconds_is_carried_out(tmp_path: pathlib.Path) -> None:
    """One second before the deadline the yes still works."""
    steer, service, shop = fresh(tmp_path)
    answer = yes_after(steer, service, 119)
    assert answer["outcome"] in {"ok", "sent"}
    assert len(said_events(shop)) == 1


def test_a_yes_at_121_seconds_is_refused_with_a_step_to_ask_again(tmp_path: pathlib.Path) -> None:
    """After the deadline nothing is done, and the say asks for the question again."""
    steer, service, shop = fresh(tmp_path)
    answer = yes_after(steer, service, 121)
    assert (answer["outcome"], answer["reason"]) == ("refused", "code_expired")
    assert answer["say"].endswith("Ask me again.")
    assert said_events(shop) == []


def test_a_yes_used_twice_is_refused_and_done_once(tmp_path: pathlib.Path) -> None:
    """The second yes with the same code changes nothing."""
    steer, service, shop = fresh(tmp_path)
    step_one = steer.call("devorg_say", ASK)
    first = steer.call("devorg_say", {"code": step_one["code"]})
    service.clock = NOW + timedelta(seconds=5)
    second = steer.call("devorg_say", {"code": step_one["code"]})
    assert first["outcome"] in {"ok", "sent"}
    assert (second["outcome"], second["reason"]) == ("nothing", "code_used")
    assert "Nothing was done twice." in second["say"]
    assert len(said_events(shop)) == 1


def test_a_yes_sent_with_another_token_is_refused(tmp_path: pathlib.Path) -> None:
    """A code belongs to the token that asked; another token's yes opens nothing."""
    caller = Caller()
    steer, _service, shop = fresh(tmp_path, caller)
    step_one = steer.call("devorg_say", ASK)
    caller.held = "second"
    foreign = steer.call("devorg_say", {"code": step_one["code"]})
    assert (foreign["outcome"], foreign["reason"]) == ("refused", "code_unknown")
    assert foreign["say"].endswith("Tell me again what you want done.")
    assert said_events(shop) == []
    caller.held = "first"
    assert steer.call("devorg_say", {"code": step_one["code"]})["outcome"] in {"ok", "sent"}


def test_a_yes_for_another_question_is_refused(tmp_path: pathlib.Path) -> None:
    """A code given to another tool, or replaced by a newer question, opens nothing."""
    steer, _service, shop = fresh(tmp_path, Caller())
    step_one = steer.call("devorg_say", ASK)
    elsewhere = steer.call("devorg_answer", {"code": step_one["code"]})
    steer.call("devorg_say", {"issue": 13, "text": "Show the amount in bold."})
    replaced = steer.call("devorg_say", {"code": step_one["code"]})
    for refused in (elsewhere, replaced):
        assert (refused["outcome"], refused["reason"]) == ("refused", "code_unknown")
    assert said_events(shop) == []


def test_the_real_start_binds_each_code_to_the_token_file(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plug-in the command line starts reads the token file at each call."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    token_file = tmp_path / "voice-token"
    token_file.write_text("first\n")
    token_file.chmod(0o600)
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "devorg-state"))
    built: list[plugin_module.VoicePlugin] = []

    def _build(plugin: plugin_module.VoicePlugin) -> SilentServer:
        built.append(plugin)
        return SilentServer()

    monkeypatch.setattr(plugin_module, "build_server", _build)
    flags = ["--simulate", "--fixture", str(shop), "--state-dir", str(tmp_path / "state")]
    plugin_module.main([*flags, "--clock", NOW.isoformat(), "--voice-token-file", str(token_file)])
    plugin = built[-1]
    assert plugin.steer_service is not None
    plugin.steer_service.seen_timeout = 0.0
    step_one = plugin.say(issue=13, text=SAY_TEXT)
    token_file.write_text("second\n")
    foreign = plugin.say(code=step_one["code"])
    assert (foreign["outcome"], foreign["reason"]) == ("refused", "code_unknown")
    assert said_events(shop) == []
