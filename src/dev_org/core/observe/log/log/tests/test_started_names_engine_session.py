"""A delivery's start record names its engine session (issue #5942, DEL-R44).

One seamed look starts #11 with the scripted engine. The ``delivery.started``
record carries ``engine_session``: the id the script gives the session, or
null when it gives none. ``dev-org transcript 11`` then finds that session
from the journal's start record alone.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.tests.test_seams import cet, issue_records, look, one_record, seam
from dev_org.core.observe.log.log import InvalidRecordError, make_record
from dev_org.entries.commands import transcript as transcript_command
from dev_org.model.board.board import BoardIssue
from dev_org.service.delivery.session_history_wiring import Entry

if TYPE_CHECKING:
    import types

__all__ = ["seam"]

#: The id the scripted engine gives its session.
SESSION = "ses_7c1e04b9a2f3"


def _name_session(seam: types.SimpleNamespace, session: object) -> None:
    """Let the script's first step for #11 name the engine's session."""
    script = seam.engine_dir / "script.jsonl"
    lines = script.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[1])
    first["session"] = session
    lines[1] = json.dumps(first)
    script.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _started(seam: types.SimpleNamespace) -> dict[str, object]:
    """The payload of #11's one start record after one look."""
    assert look(seam, cet(9, 0, 5)) == 0
    payload = one_record(issue_records(seam), "delivery.started")["payload"]
    assert isinstance(payload, dict)
    return payload


def test_the_start_record_carries_the_engines_session_id(seam: types.SimpleNamespace) -> None:
    """AC1: the session the engine opened is named on ``delivery.started``."""
    _name_session(seam, SESSION)
    assert _started(seam)["engine_session"] == SESSION


@pytest.mark.parametrize("given", [None, "", "   "])
def test_no_id_from_the_engine_reads_null(seam: types.SimpleNamespace, given: object) -> None:
    """AC2: without the engine's id the field is null, never empty or made up (BOX-R6)."""
    _name_session(seam, given)
    payload = _started(seam)
    assert "engine_session" in payload
    assert payload["engine_session"] is None


def test_an_empty_session_id_cannot_be_written() -> None:
    """AC2: the journal refuses an empty ``engine_session``; null is the only blank."""
    payload: dict[str, object] = {
        "engine": "scripted",
        "model": None,
        "node": "local",
        "branch": "devorg/11-x",
        "of": 3,
        "failures": 0,
        "ends_by": None,
        "kept": None,
        "engine_session": "",
    }
    with pytest.raises(InvalidRecordError, match="engine_session"):
        make_record("delivery.started", "example/shop", payload, issue=11, attempt=1)


def test_transcript_finds_the_session_from_the_start_record_alone(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: with no stored attempt, ``transcript`` reads the session the start record names."""
    _name_session(seam, SESSION)
    assert look(seam, cet(9, 0, 5)) == 0
    asked: list[str] = []

    def entries(session_id: str) -> list[Entry]:
        asked.append(session_id)
        return [Entry(at=None, kind="says", text="the cart total now adds shipping")]

    issue = BoardIssue(external_id="11", title="Cart total includes shipping")
    monkeypatch.setattr(transcript_command, "_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(transcript_command, "_store", lambda: None)
    monkeypatch.setattr(transcript_command, "_entries", entries)
    capsys.readouterr()
    assert cli.main(["transcript", "11"]) == 0
    assert asked == [SESSION]
    assert "the cart total now adds shipping" in capsys.readouterr().out
