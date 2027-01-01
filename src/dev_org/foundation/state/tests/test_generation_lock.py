"""Generation 2 locks its specification against the loop (GEN-R46).

From generation 2 the parent refuses to start a build whose settings grant
the protected class ``specification`` in ``DEV_ORG_AUTONOMOUS_MERGE``, and
the record's ``Kept apart`` line names the switch's value.
"""

from __future__ import annotations

import json
import pathlib
import re

from dev_org.core.generation.build.build import build_start
from dev_org.foundation.state.generation_record import text as record
from dev_org.model.results.generation_lock import SWITCH, granted_classes, lock_refusal, switch_text

SPEC = pathlib.Path(__file__).resolve().parents[5] / "spec" / "generations.md"


class _ReadyBoard:
    """A board whose first slice the owner has marked ready."""

    def fetch_changes(self) -> list[dict[str, object]]:
        """One ready delivery slice."""
        return [{"external_id": "2", "labels": ["type:delivery", "ready"], "body": ""}]


def _twin() -> dict:
    """The twin of GEN-E15, read from the specification."""
    text = SPEC.read_text()
    found = re.search(r"```json\n(.*?)```", text[text.index("**Example GEN-E15.**") :], re.DOTALL)
    assert found
    return json.loads(found.group(1))


def test_build_start_refuses_generation_2_when_the_switch_grants_specification():
    start = build_start(
        _ReadyBoard(),
        configured_projects=["devorg"],
        generation=2,
        settings={SWITCH: "credentials, Specification"},
    )
    assert start.started is False
    assert SWITCH in start.reason
    assert "specification" in start.reason


def test_build_start_starts_generation_2_when_specification_is_not_granted():
    for settings in ({}, {SWITCH: ""}, {SWITCH: "credentials"}):
        start = build_start(_ReadyBoard(), configured_projects=["devorg"], generation=2, settings=settings)
        assert start.started is True, settings


def test_generation_1_keeps_its_experiment():
    assert lock_refusal(1, {SWITCH: "specification"}) is None
    assert lock_refusal(3, {SWITCH: "specification"}) is not None


def test_granted_classes_reads_the_switch_like_the_merge_gate():
    assert granted_classes({SWITCH: " Specification , ,credentials"}) == {"specification", "credentials"}
    assert granted_classes(None) == frozenset()


def test_the_kept_apart_line_names_the_switch_value():
    twin = _twin()
    twin["kept_apart"] = "enforced"
    twin["autonomous_merge"] = "credentials"
    lines = record.render(twin).splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("Kept apart"))
    assert lines[at + 1].strip() == f"{SWITCH}=credentials"


def test_the_kept_apart_line_says_when_the_switch_is_unset():
    assert switch_text("") == f"{SWITCH} unset: the specification waits for the owner"
    twin = _twin()
    twin["kept_apart"] = "told_only"
    twin["autonomous_merge"] = ""
    assert f"{SWITCH} unset" in record.render(twin)
