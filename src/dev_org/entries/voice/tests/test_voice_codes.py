"""One-time codes: one open code, 120 seconds, working once (VOICE-R18).

The plug-in keeps at most one open code. The same call again returns
the same code with the time left; any other step one cancels it. A
used code says so, an expired one says so, and a cancelled, invented
or restart-lost code is simply unknown.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from dev_org.entries.voice.codes import CODE_TTL_SECONDS, CodeStore

NOW = datetime(2026, 12, 2, 8, 31, tzinfo=UTC)
CODE_FORM = re.compile(r"^[a-z0-9]{24}$")


def issue(store: CodeStore, now: datetime = NOW, **overrides: object) -> tuple[str, int]:
    """One step one: say words to issue 13, unless told otherwise."""
    call: dict[str, object] = {
        "tool": "devorg_say",
        "action": "say",
        "issue": 13,
        "text": "Keep the currency symbol in front of the amount.",
    }
    call.update(overrides)
    opened, expires_in = store.issue(
        tool=str(call["tool"]),
        action=str(call["action"]),
        issue=call["issue"] if isinstance(call["issue"], int) else None,
        text=call["text"] if isinstance(call["text"], str) else None,
        now=now,
    )
    return opened.code, expires_in


def test_a_code_is_24_lowercase_characters_and_lasts_120_seconds() -> None:
    """Form and lifetime of the code a step one hands back."""
    store = CodeStore()
    code, expires_in = issue(store)
    assert CODE_FORM.match(code)
    assert expires_in == CODE_TTL_SECONDS == 120
    assert store.open_code is not None
    assert store.open_code.expires_at == NOW + timedelta(seconds=120)


def test_the_same_call_again_returns_the_same_code_with_the_time_left() -> None:
    """Repeating a step one does not spend its code or restart its clock."""
    store = CodeStore()
    code, _ = issue(store)
    again, expires_in = issue(store, now=NOW + timedelta(seconds=30))
    assert again == code
    assert expires_in == 90


def test_any_other_step_one_cancels_the_open_code() -> None:
    """A different question replaces the open one; the old yes finds nothing."""
    store = CodeStore()
    code, _ = issue(store)
    other, _ = issue(store, now=NOW + timedelta(seconds=10), issue=12, text="Other words.")
    assert other != code
    assert store.open_code is not None
    assert store.open_code.code == other
    assert store.redeem(code, tool="devorg_say", now=NOW + timedelta(seconds=20)).status == "unknown"


def test_a_code_works_once_and_then_says_it_was_used() -> None:
    """First redemption opens the question; the second is ``code_used``."""
    store = CodeStore()
    code, _ = issue(store)
    first = store.redeem(code, tool="devorg_say", now=NOW + timedelta(seconds=5))
    assert first.status == "open"
    assert first.opened is not None
    assert first.opened.issue == 13
    assert store.open_code is None
    assert store.redeem(code, tool="devorg_say", now=NOW + timedelta(seconds=6)).status == "used"


def test_a_code_after_120_seconds_is_expired_and_stays_expired() -> None:
    """Late is late, at the boundary and after it."""
    store = CodeStore()
    code, _ = issue(store)
    assert store.redeem(code, tool="devorg_say", now=NOW + timedelta(seconds=120)).status == "expired"
    assert store.redeem(code, tool="devorg_say", now=NOW + timedelta(seconds=180)).status == "expired"


def test_a_code_just_before_the_deadline_still_works() -> None:
    """One second left is still open."""
    store = CodeStore()
    code, _ = issue(store)
    result = store.redeem(code, tool="devorg_say", now=NOW + timedelta(seconds=119))
    assert result.status == "open"


def test_a_never_given_code_is_unknown() -> None:
    """Invented, empty and missing codes open nothing."""
    store = CodeStore()
    assert store.redeem("z" * 24, tool="devorg_say", now=NOW).status == "unknown"
    assert store.redeem("", tool="devorg_say", now=NOW).status == "unknown"
    assert store.redeem(None, tool="devorg_say", now=NOW).status == "unknown"


def test_a_code_lost_in_a_restart_is_unknown() -> None:
    """A fresh store knows nothing of the codes a dead plug-in gave."""
    store = CodeStore()
    code, _ = issue(store)
    restarted = CodeStore()
    assert restarted.redeem(code, tool="devorg_say", now=NOW + timedelta(seconds=5)).status == "unknown"


def test_a_code_given_to_another_tool_is_unknown_there_and_stays_open() -> None:
    """A code works for the tool that gave it, and only that tool."""
    store = CodeStore()
    code, _ = issue(store)
    assert store.redeem(code, tool="devorg_answer", now=NOW).status == "unknown"
    assert store.open_code is not None
    assert store.redeem(code, tool="devorg_say", now=NOW).status == "open"


def test_an_expired_same_call_issues_a_fresh_code_and_remembers_the_old() -> None:
    """Asking again after the deadline gives a new code, not the dead one."""
    store = CodeStore()
    code, _ = issue(store)
    fresh, expires_in = issue(store, now=NOW + timedelta(seconds=121))
    assert fresh != code
    assert expires_in == 120
    assert store.redeem(code, tool="devorg_say", now=NOW + timedelta(seconds=122)).status == "expired"
