"""The delivery pin: dev-org runs a pinned known-good version, not newest main (t-GH-852).

On 14 December a merged rule about pull request text refused every draft for a
day, and the loop that delivers dev-org's own repair could not run because it
was itself on the newest main. This pins the version the deliveries run and
proves a newer main before adopting it (ADR-DEV-034): the pin lives in the
operator's settings, a new main is adopted only after one trial delivery opens
a pull request whose checks pass, and a failed trial keeps the old pin and is
retried only at the next change to main — never looping on the same one.

The pure decision core lives in ``dev_org.service`` so the tests and the night
watch run the same function and cannot drift; these tests drive it with a fake
operator home so nothing on the machine is touched.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from dev_org import service, settings


@pytest.fixture
def operator(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """Point ``service``'s config folder inside ``tmp_path`` (a fake operator home).

    The pin file lives on the settings module and the follow trace on the
    service's ``CONFIG_DIR``, both read at call time, so pointing the two
    inside ``tmp_path`` keeps every read and write off the operator's files.
    """
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(service, "CONFIG_DIR", config)
    monkeypatch.setattr(settings, "PIN_FILE", config / "pin")
    return config


def _read_pin(operator: pathlib.Path) -> str | None:
    """The pin file's bare SHA, or None when absent."""
    try:
        value = (operator / "pin").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def test_the_pin_is_read_from_the_operators_settings(operator: pathlib.Path) -> None:
    """AC1: the pinned version is recorded in the operator's settings file."""
    (operator / "pin").write_text("0123456789abcdef\n", encoding="utf-8")
    assert settings._pinned_code() == "0123456789abcdef"  # noqa: SLF001 - the pin read contract


def test_an_absent_pin_means_unpinned(operator: pathlib.Path) -> None:
    """AC1: no pin file is the old behaviour — the running checkout is the version.

    ``operator`` points the config folder inside tmp and writes nothing to the
    pin file, so ``_pinned_code`` sees an absent pin and reports None, never a
    value from the operator's own settings.
    """
    assert operator is not None  # the fixture has isolated the settings folder
    assert settings._pinned_code() is None  # noqa: SLF001 - the documented absent-pin default


def test_a_written_pin_lands_in_the_operators_settings(operator: pathlib.Path) -> None:
    """AC1: the pin write records the chosen commit, readable back."""
    settings._write_pinned_code("fedcba9876543210")  # noqa: SLF001 - the pin write contract
    assert _read_pin(operator) == "fedcba9876543210"
    assert settings._pinned_code() == "fedcba9876543210"  # noqa: SLF001 - the pin read contract


def test_the_loop_start_names_the_pinned_version(operator: pathlib.Path) -> None:
    """AC1: the loop's startup line names the pinned version, not the newest main.

    ``_pin_startup_line`` is prefixed with the pin's short sha when a pin is
    set, so a human sees which known-good dev-org the loop runs.
    """
    (operator / "pin").write_text("0123456789abcdef\n", encoding="utf-8")
    line = service._pin_startup_line()  # noqa: SLF001 - the startup-line contract
    assert line == "0123456789ab"


def test_a_newer_main_triggers_a_trial() -> None:
    """AC2: when main moves past the pin, the watch runs one trial delivery."""
    assert settings._pin_decision(pinned="a" * 40, main="b" * 40, tried=None) == "trial"  # noqa: SLF001


def test_main_that_is_the_pin_needs_no_trial() -> None:
    """AC2: a main that already equals the pin is the known-good version."""
    sha = "a" * 40
    assert settings._pin_decision(pinned=sha, main=sha, tried=None) == "on_pin"  # noqa: SLF001


def test_a_pass_after_the_trial_then_moves_the_pin(operator: pathlib.Path) -> None:
    """AC2: a trial whose pull request checks pass lets the pin move to the new main.

    The night watch calls ``_write_pinned_code`` with the new main only on a
    green trial; afterwards ``_pin_decision`` reports ``on_pin`` for it because
    main and the pin are the same commit again.
    """
    old, new = "a" * 40, "b" * 40
    (operator / "pin").write_text(old + "\n", encoding="utf-8")
    assert settings._pin_decision(pinned=old, main=new, tried=None) == "trial"  # noqa: SLF001
    settings._write_pinned_code(new)  # noqa: SLF001 - records the green trial's new main
    assert settings._pinned_code() == new  # noqa: SLF001
    assert settings._pin_decision(pinned=new, main=new, tried=None) == "on_pin"  # noqa: SLF001


def test_a_failed_trial_keeps_the_old_pin_and_is_not_retried() -> None:
    """AC3: a failed trial keeps the old pin and is not retried on the same main.

    After a failed trial the watch records the trial's main as ``tried``; the
    same main then yields ``keep``, so the watch does not burn the same broken
    version through again in a tight loop.
    """
    old, new = "a" * 40, "b" * 40
    assert settings._pin_decision(pinned=old, main=new, tried=new) == "keep"  # noqa: SLF001


def test_a_failed_trial_is_retried_at_the_next_change_to_main() -> None:
    """AC3: a trial is retried when main moves to a *different* commit.

    The ``tried`` marker names one exact main, so a later ``main`` is tried
    fresh even though the earlier one failed.
    """
    old, failed, later = "a" * 40, "b" * 40, "c" * 40
    assert settings._pin_decision(pinned=old, main=failed, tried=failed) == "keep"  # noqa: SLF001
    assert settings._pin_decision(pinned=old, main=later, tried=failed) == "trial"  # noqa: SLF001


def test_a_failed_trial_has_its_reason_journaled_with_the_old_pin(
    operator: pathlib.Path,
) -> None:
    """AC3: the trace records why the pin was kept, alongside the old pin.

    ``_journal_pin_event`` is best-effort and writes to the follow trace a line
    the tilsyn and the morning report read, naming the failed main and that the
    old pin was kept.
    """
    old, new = "a" * 40, "b" * 40
    (operator / "pin").write_text(old + "\n", encoding="utf-8")
    reason = settings._pin_trial_reason(old, new, "failed")  # noqa: SLF001

    service._journal_pin_event("pin.trial_failed", {"trace": reason})  # noqa: SLF001

    trace = (operator / "follow.jsonl").read_text(encoding="utf-8")
    record = json.loads(trace.strip())
    assert record["event_type"] == "pin.trial_failed"
    assert "keeping the delivery pin" in reason
    assert old in reason


def test_a_failed_trial_write_never_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC3: an unwritable trace never fails the loop — the pin's files are the truth.

    Like every observation write (A28), a journal failure is absorbed, never a
    reason the pin decision stops.
    """
    monkeypatch.setattr(service, "CONFIG_DIR", pathlib.Path("/nonexistent-ghost-dir"))
    service._journal_pin_event("pin.trial_failed", {"trace": "why"})  # noqa: SLF001


def test_unpinned_rigs_are_not_forced_to_trial() -> None:
    """The pin is opt-in: without a pin, no newer main forces a trial.

    An unpinned rig keeps its old advance-to-main behaviour, so the change does
    not disturb an existing deployment mid-flight.
    """
    assert settings._pin_decision(pinned=None, main="b" * 40, tried=None) == "keep"  # noqa: SLF001
