"""A new need reaches the bridge as one news item within a minute (VOICE-R23).

The watch runs against a copy of the reference records with a stand-in
clock, which its sleep moves on, and a stand-in bridge, which keeps what it
is handed. A need is written to the log while the watch waits; the item
must reach the bridge within 60 seconds of the event's time, once, and its
``say`` must follow the voice rules (VOICE-R6, VOICE-R9).
"""

from __future__ import annotations

import json
import pathlib
import shutil
from datetime import UTC, datetime, timedelta
from typing import Any

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.look.news_watch import LOOK_EVERY, watch_news
from dev_org.entries.voice.news import NEWS_LEAD
from dev_org.entries.voice.say import check_say, split_sentences

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"
START = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)
#: The event's time: just after a look, the worst moment for a watch.
EVENT_AT = START + timedelta(seconds=31)
#: Issues of the reference records that ask nothing of the operator yet.
QUIET_ISSUES = (13, 12, 11, 14)


def _write_need(shop: pathlib.Path, number: int, at: datetime) -> None:
    """Write a question on one issue to the board, and its event to the log."""
    board = json.loads((shop / "board.json").read_text())
    for issue in board["issues"]:
        if issue.get("issue") == number:
            issue["needs"] = {"kind": "question", "asks": "Which one?", "by_voice": True}
    (shop / "board.json").write_text(json.dumps(board, indent=2) + "\n")
    log = json.loads((shop / "log.json").read_text())
    stamp = at.isoformat().replace("+00:00", "Z")
    log["events"].append({"at": stamp, "issue": number, "kind": "needs_you", "group": "needs_you"})
    (shop / "log.json").write_text(json.dumps(log, indent=2) + "\n")


class _Rig:
    """The records, a stand-in clock and a stand-in bridge around one watch."""

    def __init__(self, tmp_path: pathlib.Path, needs: tuple[int, ...], looks: int) -> None:
        """Copy the records and bind a service whose clock only the sleep moves."""
        self.shop = tmp_path / "shop"
        shutil.copytree(FIXTURE, self.shop)
        self.service = LookService(
            fixture_dir=self.shop, clock=START, state_dir=tmp_path / "state", simulated=True
        )
        self.needs = needs
        self.looks_left = looks
        self.handed: list[tuple[datetime, dict[str, Any]]] = []

    @property
    def now(self) -> datetime:
        """The stand-in clock."""
        assert self.service.clock is not None
        return self.service.clock

    def bridge(self, item: dict[str, Any]) -> None:
        """The stand-in bridge: keep each item and the moment it arrived."""
        self.handed.append((self.now, item))

    def sleep(self, seconds: float) -> None:
        """Move the clock on, and write the needs once their moment has passed."""
        self.service.clock = self.now + timedelta(seconds=seconds)
        if self.needs and self.now >= EVENT_AT:
            for number in self.needs:
                _write_need(self.shop, number, EVENT_AT)
            self.needs = ()

    def keep_going(self) -> bool:
        """Run for the given number of looks, then stop."""
        self.looks_left -= 1
        return self.looks_left >= 0

    def run(self) -> list[tuple[datetime, dict[str, Any]]]:
        """Watch until the looks run out, and return what the bridge was handed."""
        watch_news(self.service, self.bridge, sleep=self.sleep, keep_going=self.keep_going)
        return self.handed


def test_a_need_written_to_the_log_reaches_the_bridge_within_sixty_seconds(tmp_path: pathlib.Path) -> None:
    """Criterion 1: one news item, handed over within a minute of the event's time."""
    handed = _Rig(tmp_path, needs=(13,), looks=4).run()
    assert len(handed) == 1
    arrived, item = handed[0]
    assert item["issue"] == 13
    assert item["since"] == "2026-12-02T08:31:31Z"
    assert arrived - EVENT_AT <= timedelta(seconds=60)
    assert LOOK_EVERY.total_seconds() <= 30


def test_the_same_need_at_later_looks_hands_no_second_item(tmp_path: pathlib.Path) -> None:
    """Criterion 2: looks long after the first hand-over bring nothing more."""
    rig = _Rig(tmp_path, needs=(13,), looks=40)
    handed = rig.run()
    assert [item["issue"] for _, item in handed] == [13]
    assert rig.now - EVENT_AT > timedelta(minutes=15)


def test_a_single_need_is_said_without_a_clock_time(tmp_path: pathlib.Path) -> None:
    """Criterion 3: the one-need item keeps the voice rules and names no time of day."""
    (_, item), *_ = _Rig(tmp_path, needs=(13,), looks=4).run()
    assert (
        item["say"]
        == "dev-org needs you: issue 13, two-decimal prices, has a question. You can answer by voice."
    )
    assert check_say(item["say"]) == []


def test_needs_begun_together_are_counted_before_the_list(tmp_path: pathlib.Path) -> None:
    """Criterion 3: several needs give their count first, at most three names, then the rest."""
    (_, item), *_ = _Rig(tmp_path, needs=QUIET_ISSUES, looks=4).run()
    say = item["say"]
    assert say.startswith(NEWS_LEAD)
    sentences = split_sentences(say.removeprefix(NEWS_LEAD).strip())
    assert sentences[0] == "4 new things."
    assert sentences[1].count("issue ") == 3
    assert sentences[1].endswith("; and 1 more.")
    assert len(sentences) <= 3
    assert item["count"] == 4
    assert check_say(say) == []
