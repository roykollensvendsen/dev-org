"""t-GH-772: a failed delivery says why in the log.

On 13 December the deliveries of #484, #502, #697 and #726 each ended about
six seconds after ``session.started`` with ``loop.delivered: result 1`` — a
success event — and no reason anywhere, while ``dev-org show`` kept saying
``running``. A failed delivery must end with one ``delivery.closed`` event
that names the outcome and, for a failure, the reason and the last error line
(also when it fails before the engine starts), and ``show``/``status`` must
read that event so an ended delivery no longer shows as running.

These tests drive the loop's own contract (a delivery that raises is a
failure) and the delivery wiring's contract (a non-zero exit is raised, not
returned as a success), then check that the ``delivery.closed`` event names
the reason and that ``show`` reads it.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

import pytest

from dev_org import service
from dev_org.cli import _loop_event_sink
from dev_org.commands import show as show_module
from dev_org.commands import status as status_module
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.delivery import DeliveryError, DeliveryRefusedError
from dev_org.service import _load_trace, _record_session_start
from dev_org.state.store import InMemoryStore

#: The moment the ended view is read (the 2026-12-13 night's failures).
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def issue(number: str) -> BoardIssue:
    """One eligible slice the loop can pick: ready, a delivery, one expected file."""
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        has_open_pr=False,
        has_branch=False,
        body=(
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
            "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
        ),
    )


class EngineClosedError(DeliveryError):
    """A delivery failure after the engine started: the channel closed."""

    def __init__(self, message: str) -> None:
        # ``DeliveryError`` stores the reason on the instance, so the code is
        # handed to the constructor; a class attribute would be overwritten.
        super().__init__(message, reason="engine_closed")


def _trace_records() -> list[dict[str, object]]:
    """Every record the loop sink wrote to the service's follow trace."""
    trace = service.CONFIG_DIR / "follow.jsonl"
    if not trace.exists():
        return []
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]


def _store_from_trace() -> InMemoryStore:
    """Replay the follow trace into an in-memory store, as ``reconstruct`` does."""
    store = InMemoryStore()
    _load_trace(service.CONFIG_DIR / "follow.jsonl", store)
    return store


def _page(store: InMemoryStore):
    """A show page at the fixed reading moment, over the given store."""
    return show_module._Page(now=NOW, width=80, ascii_marks=True, store=store)  # noqa: SLF001 - the page is a test seam


def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Point the loop's trace and store at this test's own config folder.

    ``_loop_event_sink`` writes to ``service.CONFIG_DIR`` without creating it,
    so the folder is made first; without it the writes are swallowed and the
    trace stays empty.
    """
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(service, "CONFIG_DIR", config_dir)


# ---------------------------------------------------------------------------
# The loop's one closing event: a delivered and a failed delivery both end
# with delivery.closed, and a failure names the reason and the last error line.
# ---------------------------------------------------------------------------


def test_a_delivery_that_fails_before_the_engine_starts_closes_with_the_reason(monkeypatch, tmp_path) -> None:
    """AC1: a refusal (before the engine starts) ends with a failed close.

    The 2026-12-13 night recorded these as ``loop.delivered: result 1`` — the
    success event. A delivery whose ``deliver`` raises a refused delivery must
    journal ``loop.failed`` and then its one ``delivery.closed`` end naming
    outcome ``failed``, reason ``refused`` and the last error line.
    """
    _isolate(monkeypatch, tmp_path)

    def refused_deliver(_chosen: BoardIssue) -> object:
        raise DeliveryRefusedError(
            error="GH-77 was not delivered: no engine key is set",
            why="ENGY_API_KEY is missing",
            next="add ENGY_API_KEY to keys.env, or run dev-org doctor",
            external_id="GH-77",
        )

    loop = BoardLoop(fetch=lambda: [issue("77")], deliver=refused_deliver, on_event=_loop_event_sink())
    loop.run_once()

    records = _trace_records()
    types = [record["event_type"] for record in records]
    assert "delivery.closed" in types
    assert "loop.delivered" not in types  # never the success event for a failure
    assert "loop.failed" in types
    closed = [record for record in records if record["event_type"] == "delivery.closed"]
    payload = closed[0]["payload"]
    assert payload["outcome"] == "failed"
    assert payload["reason"] == "refused"
    assert "no engine key is set" in payload["error_line"]

    # AC2/AC3: show reads the event and no longer shows the ended delivery as
    # running; its failed line carries the reason.
    store = _store_from_trace()
    facts = show_module._facts(store, "77")  # noqa: SLF001 - the facts under test
    assert facts.closed_outcome == "failed"
    state = show_module._state_of(issue("77"), facts, _page(store))  # noqa: SLF001 - the state under test
    assert state != "running"
    assert "no engine key is set" in facts.ended

    # status reads the event too: the ended delivery is not a live lane.
    attempt = store.attempts_for_task("t-GH-77")[-1]
    live = status_module._lane_facts(store, attempt)[0]  # noqa: SLF001 - the liveness under test
    assert live is False


def test_a_delivery_that_fails_after_the_engine_starts_names_its_reason(monkeypatch, tmp_path) -> None:
    """AC1: a failure after the engine starts carries the engine's reason and line.

    The session started (the entry wrote ``session.started``), then the engine
    connection closed. The ``delivery.closed`` end names outcome ``failed``,
    reason ``engine_closed`` and the last error line — the local line where
    the delivery actually stopped, not a bare ``loop.delivered: result 1``.
    """
    _isolate(monkeypatch, tmp_path)

    def engine_failure_deliver(_chosen: BoardIssue) -> object:
        # The entry starts the engine session before the attempt fails.
        _record_session_start(
            {
                "task_id": "t-GH-78",
                "external_id": "GH-78",
                "title": "t-GH-78",
                "engine": "opencode",
                "model": "engy/m1",
                "attempt_id": "a-t-GH-78-run",
                "node": "local",
            }
        )
        message = "the engine could not deliver:\n  connection dropped mid-work"
        raise EngineClosedError(message)

    loop = BoardLoop(fetch=lambda: [issue("78")], deliver=engine_failure_deliver, on_event=_loop_event_sink())
    loop.run_once()

    records = _trace_records()
    closed = [record for record in records if record["event_type"] == "delivery.closed"]
    payload = closed[0]["payload"]
    assert payload["outcome"] == "failed"
    assert payload["reason"] == "engine_closed"
    # The last error line, not the whole message: where the delivery stopped.
    assert payload["error_line"] == "connection dropped mid-work"

    store = _store_from_trace()
    facts = show_module._facts(store, "78")  # noqa: SLF001 - the facts under test
    state = show_module._state_of(issue("78"), facts, _page(store))  # noqa: SLF001 - the state under test
    assert state != "running"
    assert "connection dropped mid-work" in facts.ended


def test_a_delivered_delivery_ends_with_a_closed_event_naming_outcome_delivered(
    monkeypatch, tmp_path
) -> None:
    """AC1: a delivery that returned ends with ``delivery.closed`` outcome delivered."""
    _isolate(monkeypatch, tmp_path)

    def delivered(_chosen: BoardIssue) -> str:
        return "PR-79"

    loop = BoardLoop(fetch=lambda: [issue("79")], deliver=delivered, on_event=_loop_event_sink())
    loop.run_once()

    records = _trace_records()
    closed = [record for record in records if record["event_type"] == "delivery.closed"]
    assert closed
    payload = closed[0]["payload"]
    assert payload["outcome"] == "delivered"
    assert "reason" not in payload
    assert "error_line" not in payload
    # The success event is still journaled as before; the close adds its end.
    assert any(record["event_type"] == "loop.delivered" for record in records)


# ---------------------------------------------------------------------------
# The delivery wiring: a non-zero exit is a failure, never a loop.delivered.
# ---------------------------------------------------------------------------


def test_the_deliver_wiring_raises_on_a_non_zero_exit_so_the_loop_journals_failed(
    monkeypatch, tmp_path
) -> None:
    """The loop must not journal ``loop.delivered: result 1`` for a failure.

    ``_run_delivery`` returns an exit code; the loop's ``deliver`` contract is
    that a failure raises. ``loop_deliver`` turns a non-zero exit into a
    ``DeliveryError``, so the loop journals ``loop.failed`` and a failed
    ``delivery.closed`` — the 2026-12-13 night's false success is impossible.
    """
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(service, "_run_delivery", staticmethod(lambda _args, external_id="GH-80": 1))  # noqa: ARG005 - the false _run_delivery returns exit 1

    args = argparse.Namespace()

    def deliver(chosen: BoardIssue) -> object:
        return service.loop_deliver(args, chosen)

    loop = BoardLoop(fetch=lambda: [issue("80")], deliver=deliver, on_event=_loop_event_sink())
    loop.run_once()

    records = _trace_records()
    types = [record["event_type"] for record in records]
    assert "delivery.closed" in types
    assert "loop.failed" in types
    assert "loop.delivered" not in types  # a non-zero exit is never a success
    closed_payload = next(r["payload"] for r in records if r["event_type"] == "delivery.closed")
    assert closed_payload["outcome"] == "failed"
    assert "exit 1" in closed_payload["error_line"]

    # AC2/AC3: show reads the written event and no longer shows the delivery
    # as running.
    store = _store_from_trace()
    facts = show_module._facts(store, "80")  # noqa: SLF001 - the facts under test
    assert facts.closed_outcome == "failed"
    state = show_module._state_of(issue("80"), facts, _page(store))  # noqa: SLF001 - the state under test
    assert state != "running"
    assert facts.ended


def test_loop_deliver_raises_a_delivery_error_on_a_non_zero_exit(monkeypatch) -> None:
    """The wiring's own contract: a non-zero exit is a raised failure, a zero exit passes."""
    monkeypatch.setattr(service, "_run_delivery", staticmethod(lambda _args, external_id="GH-81": 1))  # noqa: ARG005 - the false _run_delivery returns exit 1
    args = argparse.Namespace()
    with pytest.raises(DeliveryError, match="ended without a pull request \\(exit 1\\)"):
        service.loop_deliver(args, issue("81"))
    monkeypatch.setattr(service, "_run_delivery", staticmethod(lambda _args, external_id="GH-81": 0))  # noqa: ARG005 - the false _run_delivery returns exit 0
    assert service.loop_deliver(args, issue("81")) == 0
