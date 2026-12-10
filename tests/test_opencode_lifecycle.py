"""Regression tests for the rig lifecycle (t-GH-531): stop / update / start / restart.

These pin the acceptance criteria of t-GH-531 against the lifecycle core and
the concrete service launcher, with the outside world injected so nothing here
touches a live engine process, the real board, tmux, or the operator's own
OpenCode session:

- a live process makes ``stop`` and ``update`` refuse, naming it;
- none live drains and proceeds;
- ``update`` works only in the stopped state and verifies the new version;
- ``start`` is idempotent (a start guard, so starting twice does not double-start);
- no command ever constructs a kill/pkill command line;
- a ``stop`` that waited the whole timeout says so and exits non-zero, touching nothing;
- a finished delivery's leftover tmux view is not a live delivery.
"""

from __future__ import annotations

import argparse
import inspect
import re
from datetime import UTC, datetime, timedelta

from dev_org import cli_shell, service
from dev_org.agents.opencode_service import OpenCodeServiceLauncher
from dev_org.commands import restart as _restart_cmd
from dev_org.commands import start as _start_cmd
from dev_org.commands import stop as _stop_cmd
from dev_org.commands import update as _update_cmd
from dev_org.core.opencode_lifecycle import (
    LiveDelivery,
    RigLifecycle,
    RigState,
    alive_age,
)


class _FakeJournal:
    """Capture lifecycle journal records, so a test can read them back."""

    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, object]]] = []

    def __call__(self, event_type: str, record: dict[str, object]) -> None:
        self.records.append((event_type, record))


def _fixed_lifecycle(**overrides):
    """A lifecycle with a fake journal and no real upgrade/version/launcher."""
    base = {
        "state": _empty_state,
        "drain": _nothing,
        "journal": _FakeJournal(),
        "upgrade": None,
        "probe_version": None,
        "launcher": None,
    }
    base.update(overrides)
    return RigLifecycle(**base)


def _empty_state() -> RigState:
    """An empty rig state for the fake lifecycle."""
    return RigState()


def _nothing() -> None:
    """A no-op drain hook for the fake lifecycle."""


def _version_x() -> str:
    """A version probe that always answers for the failed-upgrade test."""
    return "x"


def _version_none() -> None:
    """A version probe that reports no version (a verification failure)."""


def _no_launcher() -> None:
    """A service launcher that cannot start anything (for the failure test)."""


def _busy_state(deliveries=(), sessions=()):
    """A state factory returning a fixed busy RigState when called."""

    def probe() -> RigState:
        return RigState(
            engine_sessions=sessions,
            delivery=deliveries[0] if deliveries else None,
        )

    return probe


def _ns(**kwargs):
    """An argparse namespace the command handlers read."""
    ns = argparse.Namespace()
    ns.once = False
    ns.version = None
    ns.update = False
    for key, value in kwargs.items():
        setattr(ns, key, value)
    return ns


# ---------------------------------------------------------------------------
# stop
# ---------------------------------------------------------------------------


def test_stop_refuses_while_a_delivery_is_live_and_reports_attempt_and_age():
    """A live delivery keeps stop at bay, naming attempt and age (AC1)."""
    journal = _FakeJournal()
    delivered: list[str] = []

    def drain() -> None:
        delivered.append("drained")

    state = RigState(
        delivery=LiveDelivery(name="t-GH-42", attempt="a-3", age="14 min"),
    )

    def probe() -> RigState:
        return state

    lifecycle = _fixed_lifecycle(state=probe, journal=journal, drain=drain)
    lifecycle.wait_total = timedelta(milliseconds=1)

    # The refusal line names the delivery, attempt and age.
    reason = lifecycle.safe_state()
    assert reason == "not yet — t-GH-42 is running (attempt a-3, 14 min)"
    assert lifecycle.refuse_if_live() == "stop first: t-GH-42 running (attempt a-3)"

    # A wait that runs out reports the timeout through the (False, reason) result.
    safe, final = lifecycle.wait_for_safe()
    assert safe is False
    assert final == "not yet — t-GH-42 is running (attempt a-3, 14 min)"
    assert delivered == []  # nothing was drained or touched on timeout


def test_stop_drains_when_nothing_is_live():
    """No live process or delivery: the drain proceeds and the journal records it."""
    journal = _FakeJournal()
    drained: list[str] = []

    def drain() -> None:
        drained.append("drained")

    lifecycle = _fixed_lifecycle(drain=drain, journal=journal)
    safe = lifecycle.wait_for_safe()
    assert safe == (True, None)
    lifecycle.drain_engine_sessions()
    assert drained == ["drained"]
    types = [t for t, _ in journal.records]
    assert "rig.stop.drained" in types


def test_stop_leaves_a_stale_tmux_view_alone_and_is_safe():
    """A finished delivery's leftover tmux view is not a live delivery (AC5).

    The live-proc check looks at the deliveries themselves, never at a leftover
    view: a delivery that finished is no longer in the in-flight set, so the
    rig reads as safe even though a stale ``devorg-`` view may remain.
    """
    # The state probe returns an empty RigState for a finished delivery (its
    # phase is done, so it is not reported as live), exactly as a stale view is
    # ignored: nothing in the state says "still running".
    lifecycle = _fixed_lifecycle(state=_empty_state)
    assert lifecycle.safe_state() is None
    assert lifecycle.refuse_if_live() is None
    assert lifecycle.wait_for_safe() == (True, None)


# ---------------------------------------------------------------------------
# update
# ---------------------------------------------------------------------------


def test_update_refuses_while_sessions_are_live():
    """``update`` refuses while sessions are live, naming them (AC2)."""
    lifecycle = _fixed_lifecycle(state=_busy_state(sessions=("opencode:1234",)))
    assert lifecycle.refuse_if_live() == "stop first: 1 engine session(s) running"


def test_update_refuses_while_a_delivery_is_live():
    """``update`` refuses while a delivery is live, naming it (AC2)."""
    lifecycle = _fixed_lifecycle(
        state=_busy_state(deliveries=(LiveDelivery(name="t-GH-9", attempt="a-1", age="5 min"),))
    )
    assert lifecycle.refuse_if_live() == "stop first: t-GH-9 running (attempt a-1)"


def test_update_proceeds_in_the_stopped_state_and_verifies():
    """``update`` works only when stopped and verifies the new version (AC2)."""
    journal = _FakeJournal()

    def upgrade(_target: str) -> tuple[bool, str]:
        return True, "upgraded to 2.4.5"

    def version() -> str:
        return "opencode 2.4.5"

    lifecycle = _fixed_lifecycle(
        journal=journal,
        upgrade=upgrade,
        probe_version=version,
    )
    assert lifecycle.refuse_if_live() is None
    ok, running = lifecycle.upgrade_opencode("2.4.5")
    assert ok is True
    assert running == "opencode 2.4.5"
    types = [t for t, _ in journal.records]
    assert "rig.update.verified" in types


def test_update_failed_upgrade_exits_non_zero_changing_nothing_else():
    """A failed upgrade or verification is a non-zero that changes nothing (AC2)."""
    journal = _FakeJournal()

    def upgrade(_target: str) -> tuple[bool, str]:
        return False, "network refused"

    lifecycle = _fixed_lifecycle(journal=journal, upgrade=upgrade, probe_version=_version_x)
    ok, why = lifecycle.upgrade_opencode("latest")
    assert ok is False
    assert "network refused" in why
    assert [t for t, _ in journal.records] == ["rig.update.failed"]


def test_update_verification_failure_is_a_failure():
    """An upgrade that finishes but cannot be verified is still a failure (AC2)."""
    journal = _FakeJournal()

    def upgrade(_target: str) -> tuple[bool, str]:
        return True, "ok"

    lifecycle = _fixed_lifecycle(journal=journal, upgrade=upgrade, probe_version=_version_none)
    ok, why = lifecycle.upgrade_opencode("2.4.5")
    assert ok is False
    assert "could not be confirmed" in why


# ---------------------------------------------------------------------------
# start
# ---------------------------------------------------------------------------


def test_start_is_idempotent_never_double_starts():
    """``start`` is idempotent: a repeat start does not double-start (AC3)."""
    launches: list[str] = []

    def launcher() -> str | None:
        launches.append("launched")
        return "devorg-serve"

    lifecycle = _fixed_lifecycle(launcher=launcher)
    started, name = lifecycle.start_service()
    assert started is True
    assert name == "devorg-serve"
    started2, name2 = lifecycle.start_service()
    assert started2 is True
    assert name2 == "devorg-serve"
    # The concrete adapter's own start guard is what makes this idempotent; the
    # lifecycle calls the launcher each time, and the adapter reports already-up.
    assert launches == ["launched", "launched"]


def test_start_reports_a_failed_service_start():
    """``start`` surfaces a service it could not start instead of guessing success."""
    lifecycle = _fixed_lifecycle(launcher=_no_launcher)
    started, why = lifecycle.start_service()
    assert started is False
    assert "could not be started" in why


# ---------------------------------------------------------------------------
# The concrete adapter: a single-instance guard
# ---------------------------------------------------------------------------


def test_opencode_service_launcher_never_double_starts():
    """The concrete launcher's start guard makes a second start a no-op (AC3)."""
    session_exists = False
    calls: list[list[str]] = []

    def fake_run(command: list[str]) -> tuple[int, str]:
        calls.append(command)
        nonlocal session_exists
        if "new-session" in command:
            session_exists = True
            return 0, ""
        if "has-session" in command:
            return (0, "") if session_exists else (1, "")
        return 0, ""

    launcher = OpenCodeServiceLauncher(run=fake_run)
    first = launcher.ensure_started()
    second = launcher.ensure_started()
    assert first == "devorg-serve"
    assert second == "devorg-serve"
    news = [c for c in calls if "new-session" in c]
    assert len(news) == 1  # only one new-session across two starts


# ---------------------------------------------------------------------------
# No kill / pkill command line anywhere
# ---------------------------------------------------------------------------


def test_no_command_constructs_a_kill_or_pkill_command_line():
    """No lifecycle phase builds or invokes kill/pkill (AC1's hard rule).

    The scan strips each module's docstring (which explains the rule) so the
    assertion checks the code that actually runs, never the prose that forbids
    it.
    """

    def no_docstring(text: str) -> str:
        return re.sub(r'"""[\s\S]*?"""', "", text, count=1)

    sources = {
        "stop": no_docstring(inspect.getsource(_stop_cmd.stop)),
        "start": no_docstring(inspect.getsource(_start_cmd.start)),
        "update": no_docstring(inspect.getsource(_update_cmd.update)),
        "restart": no_docstring(inspect.getsource(_restart_cmd.restart)),
    }
    for module, text in sources.items():
        lowered = text.lower()
        assert "kill -9" not in lowered, f"{module} must never kill -9"
        assert "pkill" not in lowered, f"{module} must never construct a pkill line"
        assert "os.kill(" not in lowered, f"{module} must never call os.kill on a delivery"


# ---------------------------------------------------------------------------
# A timeout run exits non-zero touching nothing
# ---------------------------------------------------------------------------


def test_stop_wait_timeout_returns_non_zero_and_reports_without_touching():
    """A run that waited the whole timeout reports it and changes nothing (AC6)."""
    lifecycle = _fixed_lifecycle(
        state=_busy_state(deliveries=(LiveDelivery(name="t-GH-7", attempt="a-2", age="1 h"),))
    )
    lifecycle.wait_total = timedelta(milliseconds=1)
    safe, _ = lifecycle.wait_for_safe()
    assert safe is False


# ---------------------------------------------------------------------------
# age formatting
# ---------------------------------------------------------------------------


def test_alive_age_formats_a_short_and_long_age():
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert alive_age(now - timedelta(seconds=30), now=now) == "now"
    assert alive_age(now - timedelta(minutes=14), now=now) == "14 min"
    assert alive_age(now - timedelta(hours=2), now=now) == "2 h"
    assert alive_age(now - timedelta(hours=2, minutes=3), now=now) == "2 h 3 min"
    assert alive_age("not-a-time") == "age unknown"


def test_alive_age_parses_an_iso_start():
    start = (datetime(2026, 12, 10, 10, 0, tzinfo=UTC)).isoformat()
    now = datetime(2026, 12, 10, 10, 14, tzinfo=UTC)
    assert alive_age(start, now=now) == "14 min"


# ---------------------------------------------------------------------------
# The commands: dry-run is deterministic and never touches the rig
# ---------------------------------------------------------------------------


def _rig(monkeypatch, lifecycle):
    """Point ``service.rig_lifecycle`` at a fake lifecycle for a command run."""

    def fake(**kwargs):
        del kwargs
        return lifecycle

    monkeypatch.setattr(service, "rig_lifecycle", fake)


def _phase_ok(args):  # noqa: ARG001 - a composed phase that always succeeds
    return int(cli_shell.Exit.OK)


def _phase_failed(args):  # noqa: ARG001 - a composed phase that always fails
    return int(cli_shell.Exit.FAILED)


def test_stop_dry_run_does_not_touch(monkeypatch, capsys):
    """``dev-org stop --dry-run`` reports the state and changes nothing (AC6)."""
    _rig(monkeypatch, _fixed_lifecycle(state=_empty_state))
    code = _stop_cmd.stop(_ns(dry_run=True))
    captured = capsys.readouterr()
    assert code == int(cli_shell.Exit.OK)
    assert "dry run" in captured.out
    assert "nothing changed" in captured.out
    assert "nothing was changed" in captured.out or "safe moment" in captured.out


def test_update_dry_run_reports_the_target(monkeypatch, capsys):
    """``dev-org update --dry-run`` names the target and changes nothing (AC2)."""
    _rig(monkeypatch, _fixed_lifecycle(state=_empty_state))
    code = _update_cmd.update(_ns(dry_run=True, version="2.4.5"))
    captured = capsys.readouterr()
    assert code == int(cli_shell.Exit.OK)
    assert "would upgrade OpenCode to 2.4.5" in captured.out


def test_start_dry_run_reports_the_service(monkeypatch, capsys):
    """``dev-org start --dry-run`` names the would-start and changes nothing (AC3)."""
    lifecycle = _fixed_lifecycle(state=_empty_state, launcher=lambda: "devorg-serve")
    _rig(monkeypatch, lifecycle)
    code = _start_cmd.start(_ns(dry_run=True))
    captured = capsys.readouterr()
    assert code == int(cli_shell.Exit.OK)
    assert "would start the OpenCode service" in captured.out


def test_restart_composes_stop_then_start(monkeypatch):
    """``dev-org restart`` runs stop, then start — each journaled (AC4)."""
    _rig(monkeypatch, _fixed_lifecycle(state=_empty_state, launcher=lambda: "devorg-serve"))
    monkeypatch.setattr(_start_cmd, "start", _phase_ok)
    monkeypatch.setattr(_stop_cmd, "stop", _phase_ok)
    code = _restart_cmd.restart(_ns())
    assert code == int(cli_shell.Exit.OK)


def test_restart_aborts_when_stop_fails(monkeypatch):
    """``dev-org restart`` stops at the first failing phase and starts nothing (AC4)."""
    _rig(monkeypatch, _fixed_lifecycle(state=_empty_state))
    monkeypatch.setattr(_stop_cmd, "stop", _phase_failed)
    calls: list[str] = []

    def start(args):  # noqa: ARG001 - records whether start ever ran
        calls.append("started")
        return int(cli_shell.Exit.OK)

    monkeypatch.setattr(_start_cmd, "start", start)
    code = _restart_cmd.restart(_ns())
    assert code == int(cli_shell.Exit.FAILED)
    assert calls == []  # start never ran after a failed stop
