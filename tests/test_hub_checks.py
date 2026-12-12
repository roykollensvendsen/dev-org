"""The hub's checks, shared by ``doctor`` and the loop (DEL-R33, t-GH-697).

Before every attempt the loop makes the hub's checks (those of ``dev-org
doctor``, without calling the model) and refuses the attempt on a failure,
and ``dev-org start`` starts no loop on a failed hub check. This tests that
the checks live in the core and that both surfaces call the same code, so
one missing thing (a missing engine key) is refused by the loop and named by
``doctor`` with exactly the same words.
"""

from __future__ import annotations

import pathlib

import pytest

from dev_org import cli, service
from dev_org.commands import doctor as doctor_module
from dev_org.core import hub_checks
from dev_org.core.delivery import DeliveryRefusedError


def _settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, *, keys: str | None = None
) -> pathlib.Path:
    """Point the settings and keys at temporary files.

    ``keys`` is the keys.env content; ``None`` writes no key line, so the
    settings' model names a provider whose key is missing.
    """
    config = tmp_path / "config.toml"
    config.write_text('[project]\nmodel = "engy/test-model"\n', encoding="utf-8")
    keys_file = tmp_path / "keys.env"
    keys_file.write_text(f"{keys}\n" if keys is not None else "", encoding="utf-8")
    monkeypatch.setattr(service, "PROJECT_SETTINGS_FILE", config)
    monkeypatch.setattr(service, "KEYS_FILE", keys_file)
    return keys_file


def _probes_ok() -> dict[str, object]:
    """A probe map whose every required check is in place."""
    return {
        name: lambda _name=name: hub_checks.HubFinding(_name, True, "ok")
        for name in hub_checks.REQUIRED_DELIVERY
    }


# --------------------------------------------------------------------------
# The core model/engine-key verdict (DEL-R33, ADR-DEV-025)
# --------------------------------------------------------------------------


def test_model_finding_names_a_missing_key_in_place() -> None:
    """A missing key is named in the core's words, ready for both surfaces."""
    finding = hub_checks.model_finding(
        "engy/test-model",
        hub_checks.EngineKeyState("ENGY_API_KEY", "ENGY_API_KEY is missing from /x/keys.env"),
    )
    assert finding.name == "model"
    assert finding.ok is False
    assert finding.found == "ENGY_API_KEY is missing from /x/keys.env"
    assert finding.fix == "add ENGY_API_KEY=<sk-engy-...> to it"


def test_model_finding_is_ok_when_the_key_is_in_place() -> None:
    """A usable settings key is not a finding and keeps the check in place."""
    finding = hub_checks.model_finding(
        "engy/test-model", hub_checks.EngineKeyState("ENGY_API_KEY", None)
    )
    assert finding.ok is True
    assert finding.found == "engy/test-model is set, and the engine uses it"


def test_model_finding_says_no_model_is_set() -> None:
    """No model is a MISSING finding with the way to fix it."""
    finding = hub_checks.model_finding(None, None)
    assert finding.ok is False
    assert finding.found == "no model is set"


def test_first_missing_takes_the_earliest_required_finding() -> None:
    """first_missing picks the first required missing check, in page order."""
    findings = [
        hub_checks.HubFinding("program", True, "ok"),
        hub_checks.HubFinding("clone", False, "no clone", fix="clone it"),
        hub_checks.HubFinding("model", False, "no key"),
    ]
    assert hub_checks.first_missing(findings) is findings[1]
    assert hub_checks.first_missing(findings[:1]) is None


# --------------------------------------------------------------------------
# AC3: one missing key refused by the loop and named by doctor, same words
# --------------------------------------------------------------------------


def test_a_missing_engine_key_is_refused_and_named_with_the_same_words(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The loop's refusal and doctor's model row carry exactly the same words.

    Both surfaces run the core model check, so one missing key is refused by
    the attempt and named by ``dev-org doctor`` identically (DEL-R33,
    t-GH-697). The doctor row names the key's name and file, never its value.
    """
    _settings(monkeypatch, tmp_path, keys="GITHUB_APP_ID=1234")  # no ENGY_API_KEY
    monkeypatch.setattr(service, "_hub_probes", _probes_ok)

    # The doctor row for the model check.
    row = doctor_module._check_model()  # noqa: SLF001 - the shared seam under test
    assert row.state == "MISSING"

    # The real shared finding: the same the loop's gate refuses on.
    shared = hub_checks.model_finding(service._engine_model(), service._engine_key_state())
    refusal = service._refusal_from_finding(shared, external_id="GH-77")

    # Same words for the missing key: the row's found text is the refusal's why.
    assert row.found == refusal.refusal.why
    assert "ENGY_API_KEY is missing from" in row.found
    assert "keys.env" in row.found


def test_refusal_from_finding_carries_the_finding_s_words() -> None:
    """A refused attempt's diagnosis names the missing thing as doctor does."""
    finding = hub_checks.HubFinding("clone", False, "no clone of the repository", fix="clone it")
    refusal = service._refusal_from_finding(finding, external_id="GH-77")
    assert isinstance(refusal, DeliveryRefusedError)
    assert "clone is missing" in refusal.refusal.error
    assert refusal.refusal.why == "no clone of the repository"
    assert refusal.refusal.next == "clone it"


# --------------------------------------------------------------------------
# The per-attempt gate: DEL-R33 checks come before the engine session
# --------------------------------------------------------------------------


def test_the_attempt_is_refused_before_the_engine_when_a_hub_check_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A missing required hub check refuses the attempt with ``delivery.refused``.

    ``dev-org deliver`` and the loop both run the delivery through
    :func:`service._run_delivery`; the hub gate at its top refuses the attempt
    on the first required check that is not in place, before any lease or
    engine session, and writes the ``delivery.refused`` reason (DEL-R33).
    """
    _settings(monkeypatch, tmp_path)
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    monkeypatch.setattr(cli, "CONFIG_DIR", config)

    def stalled_hub() -> dict[str, object]:
        probes = _probes_ok()
        probes["clone"] = lambda: hub_checks.HubFinding(
            "clone", False, "no clone of the repository", fix="clone the repository"
        )
        return probes

    monkeypatch.setattr(service, "_hub_probes", stalled_hub)
    args = type("A", (), {"workspace": None, "node": None, "model": None, "repo": "example/shop", "command": "deliver"})()
    with pytest.raises(DeliveryRefusedError) as caught:
        service._run_delivery(args, external_id="GH-77")
    assert caught.value.refusal.why == "no clone of the repository"
    trace = (config / "follow.jsonl").read_text(encoding="utf-8")
    assert "delivery.refused" in trace
