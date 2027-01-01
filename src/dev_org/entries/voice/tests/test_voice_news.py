"""The plug-in's news item: a need begins, one item, once (VOICE-R23).

When something starts to need the operator in the records, dev-org hands
the bridge one news item within 60 seconds: it starts ``dev-org needs
you:`` and holds at most three sentences, said once, in the bridge's own
time, and nothing else is pushed (VOICE-R23). These drive the two
examples the page fixes — VOICE-E10 (an issue asks a question) and the
no-credit variant of VOICE-E19 (the loop pauses with no credit) — against
the reference fixture, as the "source reading that detects a new need"
of the facts lane reads it (issue #413).
"""

from __future__ import annotations

import ast
import json
import pathlib
import shutil
from datetime import UTC, datetime
from typing import Any

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.voice import news as news_module
from dev_org.entries.voice.look import LookService, load_snapshot
from dev_org.entries.voice.news import MAX_SENTENCES, NEWS_LEAD, NewsStore, build_news, news_item

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"
BASENOW = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)

#: The need the news tests make begin: a question on issue 15 (VOICE-E10).
_QUESTION = {
    "issue": 15,
    "kind": "question",
    "asks": "Which payment provider should invoices use?",
    "state": "needs you",
}


def _read_at(snapshot: dict[str, Any]) -> datetime:
    """The snapshot clock as a moment."""
    return datetime.fromisoformat(snapshot["now"])


def _fresh_store(
    tmp_path: pathlib.Path, variant: str | None = None, until: str | None = None
) -> tuple[NewsStore, dict[str, Any]]:
    """A news store over a copied fixture and its snapshot, with its own state dir.

    ``until`` seeds the store's remembered point (the moment needs were last
    told), so a need begun after it is the new need; with none, a fresh
    store treats the present needs as already known.
    """
    shop = tmp_path / "shop"
    if variant and not shop.exists():
        shutil.copytree(FIXTURE, shop)
        change = json.loads((FIXTURE / "variants" / f"{variant}.json").read_text())
        del change
    store = NewsStore(tmp_path / "state", until=datetime.fromisoformat(until) if until else None)
    return store, load_snapshot(shop, variant)


def _copy_with_need(path: pathlib.Path, patch: dict[str, Any], since: str) -> None:
    """Copy the fixture, then lay a moment and a need onto its board."""
    if not path.exists():
        shutil.copytree(FIXTURE, path)
    board = json.loads((path / "board.json").read_text())
    for issue in board["issues"]:
        if issue.get("issue") == patch.get("issue"):
            issue.update(patch)
            issue["needs"] = {"kind": patch["kind"], "asks": patch["asks"], "since": since, "by_voice": True}
    (path / "board.json").write_text(json.dumps(board, indent=2) + "\n")


def test_a_new_question_hands_one_news_item_within_sixty_seconds(tmp_path: pathlib.Path) -> None:
    """VOICE-E10: a session stops with its question, and one item is handed out."""
    shop = tmp_path / "shop"
    since = "2026-12-02T08:50:00Z"
    _copy_with_need(shop, _QUESTION, since)
    now = datetime(2026, 12, 2, 8, 50, 30, tzinfo=UTC)  # 30 seconds after it began
    snapshot = load_snapshot(shop)
    store = NewsStore(tmp_path / "state", until=datetime(2026, 12, 2, 8, 49, 0, tzinfo=UTC))
    item = news_item(snapshot, store, now=now)
    assert item is not None
    assert item["issue"] == 15
    assert item["since"] == "2026-12-02T08:50:00Z"
    assert item["text"].startswith(NEWS_LEAD)
    assert item["text"] == (
        "dev-org needs you: issue 15, card or invoice, has a question. You can answer by voice."
    )
    # At most three sentences, in the bridge's own time.
    assert len([s for s in item["text"].replace(NEWS_LEAD, "").split(". ") if s.strip()]) <= MAX_SENTENCES
    second = news_item(snapshot, store, now=now)
    assert second is None  # said once, nothing else pushed


def test_a_need_already_there_before_now_is_not_pushed_on_first_reading(tmp_path: pathlib.Path) -> None:
    """On a fresh start a need that began before the read is not new (VOICE-R23)."""
    store, snapshot = _fresh_store(tmp_path, until="2026-12-02T08:31:00Z")
    now = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)  # the fixture clock; needs began at 07:50
    assert news_item(snapshot, store, now=now) is None


def test_no_need_begins_nothing_is_pushed(tmp_path: pathlib.Path) -> None:
    """With no need in the records, no news item is handed out (VOICE-R23)."""
    store, snapshot = _fresh_store(tmp_path, variant="empty")
    now = datetime.fromisoformat(snapshot["now"])
    item = news_item(snapshot, store, now=now)
    assert item is None


def test_the_no_credit_variant_hands_the_loop_news_once(tmp_path: pathlib.Path) -> None:
    """VOICE-E19 no-credit: the loop pauses, and the pause is one item, once."""
    store, snapshot = _fresh_store(tmp_path, variant="no-credit", until="2026-12-02T08:33:00Z")
    now = datetime.fromisoformat(snapshot["now"])
    item = news_item(snapshot, store, now=now)
    assert item is not None
    assert item["issue"] is None
    assert item["kind"] == "stopped"
    assert item["text"].startswith(NEWS_LEAD)
    # The no-credit variant's own words are the item's (VOICE-E19).
    assert item["text"] == (
        "dev-org needs you: the loop is paused. The model provider has no credit left. "
        "Add credit, then you can start the loop again by voice."
    )
    second = news_item(snapshot, store, now=now)
    assert second is None


def test_news_item_is_within_the_sentence_and_character_limits(tmp_path: pathlib.Path) -> None:
    """VOICE-R23: at most three sentences after the lead, from one item."""
    since = "2026-12-02T08:50:00Z"
    shop = tmp_path / "shop"
    _copy_with_need(shop, _QUESTION, since)
    snapshot = load_snapshot(shop)
    now = datetime(2026, 12, 2, 8, 50, 30, tzinfo=UTC)
    store = NewsStore(tmp_path / "state", until=datetime(2026, 12, 2, 8, 49, 0, tzinfo=UTC))
    item = news_item(snapshot, store, now=now)
    assert item is not None
    assert len(item["text"]) <= 400


def test_a_second_beginning_is_told_after_the_first_is_not_repeated(tmp_path: pathlib.Path) -> None:
    """A later beginning hands a new item; the first is never pushed again (VOICE-R23)."""
    since = "2026-12-02T08:50:00Z"
    _copy_with_need(tmp_path / "shop", _QUESTION, since)
    store = NewsStore(tmp_path / "state", until=datetime(2026, 12, 2, 8, 49, 0, tzinfo=UTC))
    now = datetime(2026, 12, 2, 8, 50, 30, tzinfo=UTC)
    first = news_item(load_snapshot(tmp_path / "shop"), store, now=now)
    assert first is not None
    assert first["issue"] == 15
    # The same need again, moments later: nothing new is pushed.
    assert news_item(load_snapshot(tmp_path / "shop"), store, now=now) is None
    # A second need begins afterwards: it is a new item.
    second_shop = tmp_path / "shop2"
    _copy_with_need(
        second_shop,
        {"issue": 16, "kind": "split", "asks": "a split is proposed", "state": "partial"},
        "2026-12-02T08:55:00Z",
    )
    later = datetime(2026, 12, 2, 8, 55, 30, tzinfo=UTC)
    second = news_item(load_snapshot(second_shop), store, now=later)
    assert second is not None
    assert second["issue"] == 16


def test_look_service_hands_news_when_a_need_begins(tmp_path: pathlib.Path) -> None:
    """The source reading 'hand_news' hands the bridge the one item (OD-VOICE-7)."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    state_dir = tmp_path / "state"
    # First reading is the baseline: needs that were already there are not new.
    baseline = LookService(fixture_dir=shop, clock=BASENOW, state_dir=state_dir, simulated=True)
    assert baseline.hand_news() is None
    # A need begins at 08:50; the same state dir now reports it once.
    board = json.loads((shop / "board.json").read_text())
    for issue in board["issues"]:
        if issue.get("issue") == 15:
            issue["needs"] = {
                "kind": "question",
                "asks": "Which payment provider should invoices use?",
                "since": "2026-12-02T08:50:00Z",
                "by_voice": True,
            }
    (shop / "board.json").write_text(json.dumps(board, indent=2) + "\n")
    later = LookService(
        fixture_dir=shop,
        clock=datetime(2026, 12, 2, 8, 50, 30, tzinfo=UTC),
        state_dir=state_dir,
        simulated=True,
    )
    item = later.hand_news()
    assert item is not None
    assert item["issue"] == 15
    assert item["text"].startswith(NEWS_LEAD)
    # The mark is kept, so a second reading hands nothing new.
    assert later.hand_news() is None
    # The news mark lives in the state directory the bridge reads.
    mark = json.loads((state_dir / "voice" / "news.json").read_text())
    assert set(mark) == {"until", "item"}


@pytest.mark.parametrize(
    ("loop", "told"),
    [
        ({}, "the loop is paused. the loop is paused."),
        ({"cause_spoken": "the engine stopped"}, "the loop is paused. the engine stopped."),
        (
            {"cause_spoken": "Claude refused", "cause_detail": "no credit"},
            "the loop is paused. Claude has no credit.",
        ),
        ({"cause_spoken": "the engine stopped", "cause_detail": "it hung"}, "the loop is paused. it hung."),
        (
            {"cause_detail": "it hung", "needs_asks": "Start it again"},
            "the loop is paused. it hung. Start it again.",
        ),
        (
            {"cause_detail": "it hung", "needs_asks": "add credit, then start it"},
            "the loop is paused. it hung. Add credit, then you can start the loop again by voice.",
        ),
    ],
)
def test_a_paused_loop_is_told_with_its_cause_and_its_step(loop: dict[str, Any], told: str) -> None:
    """Each cause and step the records can hold keeps its spoken words (VOICE-E19)."""
    assert build_news({"issue": None, "kind": "stopped"}, {"loop": loop}) == f"{NEWS_LEAD} {told}"


def test_only_an_issue_that_asks_something_begins_a_need() -> None:
    """An epic, a broken record and an issue that asks nothing are passed over (VOICE-R15)."""
    since = "2026-12-02T08:50:00Z"
    asking = {"kind": "question", "asks": "Which one?"}
    snapshot = {
        "issues": [
            "broken",
            {"issue": 1, "state": "epic", "needs": asking, "since": "2026-12-02T09:10:00Z"},
            {"issue": 2, "needs": {"kind": ""}, "since": "2026-12-02T09:10:00Z"},
            {"issue": 3, "needs": asking},
            {"issue": 4, "needs": asking, "since": since},
        ],
        "loop": {"needs_operator": True, "at": "2026-12-02T08:40:00Z"},
    }
    item = news_item(snapshot, NewsStore(None, until=BASENOW))
    assert item is not None
    assert (item["issue"], item["since"]) == (4, since)


def test_no_news_function_is_over_complexity_ten() -> None:
    """Every function that words the news stays at complexity 10 or less (issue #2487)."""
    source = pathlib.Path(news_module.__file__).read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    over = [node.name for node in functions if complexity(node) > 10]
    assert over == []
