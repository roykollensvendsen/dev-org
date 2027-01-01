"""The end of an attempt counts its retried model calls (issue #6043, DEL-R55).

``dev-org show <issue>`` and the pull request's details add up the
``retries`` of the attempt's ``session.usage`` records and print the same
words. The board, the log and git are stand-ins; the reading and the writing
are dev-org's own.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dev_org import cli
from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin, PrFacts
from dev_org.entries.commands import show as show_command
from dev_org.entries.commands.status import show_gather
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, AttemptOutcome
from dev_org.service.hosts import board_wiring

_START = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)

#: The words both places print before any retried call, for sessions with no other figure.
_UNKNOWN = "engine time unknown, tokens unknown, money unknown"


def _payloads(*retries: int | None) -> list[dict[str, object]]:
    """One usage record per session, each with the retries its engine reported."""
    return [{"retries": count} for count in retries]


class _Writer(PrBodyMixin):
    """The body writer with a fixed engine and clock, and no git to read."""

    engine_name, model, session_id = "opencode", "glm-5", "ses-1"

    def _now(self) -> datetime:
        return _START

    def _git(self, *args: str) -> str:
        del args  # no git in this test
        return ""

    def _changed_paths(self, branch: str) -> list[str]:
        del branch  # no git in this test
        return []

    def body(self, facts: PrFacts) -> str:
        """The whole body written from ``facts``."""
        return self._pr_body(facts, report=None, budget_s=60)


def _in_details(payloads: list[dict[str, object]]) -> str:
    """What the ``Used`` line of a whole pull request body says."""
    facts = PrFacts(
        external_id="GH-13",
        branch="b",
        title="Prices",
        verification={},
        verified_head="abc",
        outcome=AttemptOutcome(kind=OUTCOME_COMPLETE),
        usage=tuple(payloads),
    )
    lines = [line for line in _Writer().body(facts).splitlines() if line.startswith("- Used: ")]
    assert len(lines) == 1
    return lines[0].removeprefix("- Used: ").removesuffix(".")


def _store(payloads: list[dict[str, object]]) -> InMemoryStore:
    """Issue 13 with one finished attempt that wrote ``payloads``."""
    store = InMemoryStore()
    store.save_task(Task(id="t-GH-13", organization_id="o-1", project_id="p-1", title="Prices"))
    ended = _START + timedelta(minutes=30)
    store.save_attempt(
        Attempt(id="a-1", task_id="t-GH-13", status="completed", started_at=_START, ended_at=ended)
    )
    for number, payload in enumerate(payloads):
        store.append_event(
            Event(
                id=f"ev-{number}",
                event_type="session.usage",
                organization_id="o-1",
                project_id="p-1",
                task_id="t-GH-13",
                attempt_id="a-1",
                source="dev-org",
                occurred_at=ended,
                recorded_at=ended,
                payload=payload,
            )
        )
    return store


class _Show:
    """Runs ``dev-org show 13`` over an attempt's records."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self._monkeypatch, self._capsys = monkeypatch, capsys

    def used(self, payloads: list[dict[str, object]]) -> str:
        """The ``used`` row for ``payloads``, its wrapped lines joined."""
        store = _store(payloads)
        self._monkeypatch.setattr(show_gather, "_store", lambda: store)
        assert cli.main(["show", "13"]) == 0
        lines = self._capsys.readouterr().out.splitlines()
        start = next(index for index, line in enumerate(lines) if line.startswith("used "))
        row = [lines[start].removeprefix("used").strip()]
        for line in lines[start + 1 :]:
            if not line.startswith(" " * 9):
                break
            row.append(line.strip())
        return " ".join(row)


@pytest.fixture
def show(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> _Show:
    """The show command over a board that knows issue 13."""
    issue = BoardIssue(external_id="13", title="Prices", labels=frozenset({"type:slice"}))
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setattr(show_gather, "_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(show_gather, "_issue_of", lambda _number: issue)
    monkeypatch.setattr(
        show_command,
        "_board_or_graph",
        lambda _repo, _n: ({"schema": "dev-org.issue.v1", "issue": 13}, False),
    )
    monkeypatch.setattr(board_wiring, "show_pull_requests", object)
    return _Show(monkeypatch, capsys)


def test_retries_of_every_session_add_up_in_both_places(show: _Show) -> None:
    """AC1: sessions with 3 and 1 retries read as 4 failed requests."""
    payloads = _payloads(3, 1)
    expected = f"{_UNKNOWN}, 4 failed requests, retried (claimed)"
    assert _in_details(payloads) == expected
    assert show.used(payloads) == expected


def test_one_retry_is_singular_and_none_adds_no_words(show: _Show) -> None:
    """AC2: one retried call reads ``1 failed request``; 0 of them say nothing."""
    one, none = _payloads(1, 0), _payloads(0, 0)
    expected = f"{_UNKNOWN}, 1 failed request, retried (claimed)"
    assert _in_details(one) == expected
    assert show.used(one) == expected
    assert _in_details(none) == _UNKNOWN
    assert show.used(none) == _UNKNOWN


def test_an_unreported_count_shows_no_number(show: _Show) -> None:
    """AC3: a count that is null, or missing from an old record, is never made up."""
    old_record: dict[str, object] = {"tokens_in": None}
    for payloads in (_payloads(None, None), [old_record]):
        assert _in_details(payloads) == _UNKNOWN
        assert show.used(payloads) == _UNKNOWN


def test_a_count_only_some_sessions_reported_is_a_floor(show: _Show) -> None:
    """A session that named no count makes the sum ``at least``, as for the other figures."""
    payloads = _payloads(2, None)
    expected = f"{_UNKNOWN}, at least 2 failed requests, retried (claimed)"
    assert _in_details(payloads) == expected
    assert show.used(payloads) == expected
    assert _in_details(_payloads(0, None)) == _UNKNOWN
    assert show.used(_payloads(0, None)) == _UNKNOWN
