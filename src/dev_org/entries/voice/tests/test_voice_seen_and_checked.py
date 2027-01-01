"""What the engine reported against what dev-org checked (VOICE-R11, VOICE-R13).

The ``say`` of ``devorg_delivery`` keeps the engine's newest sign of life
after "Seen:" and what dev-org checked itself after "Checked:", in
separate sentences. An edit is seen; a commit, a check result and a
merge are checked. Nothing checked yet is said in words, never as 0.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import build_say, check_say, split_sentences

#: The reference records the voice plug-in reads when simulated.
_SHOP = Path(__file__).resolve().parents[5] / "example" / "shop"


def _sentences_starting(say: str, word: str) -> list[str]:
    """The sentences of a ``say`` that begin with one word."""
    return [sentence for sentence in split_sentences(say) if sentence.startswith(word)]


def _answer(issue: dict[str, Any]) -> dict[str, Any]:
    """A delivery answer built by hand around one running issue object."""
    return {
        "schema": "dev-org.voice.v1",
        "tool": "devorg_delivery",
        "outcome": "ok",
        "reason": None,
        "simulated": False,
        "read_at": "2026-12-02T08:31:00Z",
        "sources": {"log": "ok", "board": "ok", "engine": "ok"},
        "unreachable_since": None,
        "data": {"issue": 13, "exists": True, "issue_object": issue, "unreachable": []},
    }


def _running(rows: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """Issue 13, running, with the rows given."""
    issue: dict[str, Any] = {
        "issue": 13,
        "title": "Prices show two decimals everywhere",
        "short_name": "two-decimal prices",
        "state": "running",
        "since": "2026-12-02T08:21:02Z",
        "attempt": 1,
        "failed_attempts": 0,
        "seen_at": "2026-12-02T08:30:40Z",
        "pr": None,
        "pr_detail": None,
        "needs": None,
        "rows": rows,
    }
    issue.update(changes)
    return issue


def test_a_running_delivery_says_seen_with_its_age_and_checked_apart() -> None:
    """From the reference records: one "Seen:" with the newest sign and its age, one "Checked:"."""
    answer = LookService(fixture_dir=_SHOP).call("devorg_delivery", {"issue": 13})
    say = build_say(answer)
    seen = _sentences_starting(say, "Seen:")
    checked = _sentences_starting(say, "Checked:")
    assert seen == ["Seen: the engine edited a file 20 seconds ago."], say
    assert len(checked) == 1, say
    assert say.index(seen[0]) < say.index(checked[0])
    assert check_say(say) == [], say


def test_an_edit_is_only_seen_and_a_commit_checks_and_merge_are_only_checked() -> None:
    """The engine's edit stays under "Seen:"; commits, checks and the merge under "Checked:"."""
    rows = {
        "latest": {"at": "2026-12-02T08:30:40Z", "spoken": "the engine edited a file"},
        "commits": {"count": 2, "newest_at": "2026-12-02T08:27:55Z"},
        "checks": {"local": None, "pr": "passed", "run": True},
    }
    merged = {"state": "merged", "merged_at": "2026-12-02T08:30:00Z"}
    say = build_say(_answer(_running(rows, pr=5, pr_detail=merged)))
    (seen,) = _sentences_starting(say, "Seen:")
    (checked,) = _sentences_starting(say, "Checked:")
    assert "edited" in seen
    for checked_word in ("commit", "check", "merge"):
        assert checked_word not in seen, say
        assert checked_word in checked, say
    assert "edit" not in checked, say


def test_nothing_checked_yet_is_said_in_words_never_zero() -> None:
    """A fresh delivery and one with no checked fact at all both say "Checked:" without a 0."""
    fresh = {
        "latest": {"at": "2026-12-02T08:30:40Z", "spoken": "the engine read the issue"},
        "commits": {"count": 0, "newest_at": None},
        "checks": {"local": None, "pr": None, "run": False},
    }
    unknown = {"latest": fresh["latest"], "commits": {"count": None}}
    for issue in (_running(fresh), _running(unknown, pr=5)):
        say = build_say(_answer(issue))
        (checked,) = _sentences_starting(say, "Checked:")
        assert re.search(r"\b(nothing|no)\b", checked), checked
        assert not re.search(r"\b0\b", checked), checked
        assert check_say(say) == [], say
