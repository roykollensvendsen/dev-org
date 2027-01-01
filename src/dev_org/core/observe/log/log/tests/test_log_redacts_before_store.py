"""A secret in an event's text is stored as ``[REDACTED]`` (LOG-R31, issue #5591).

Records are never rewritten, so a secret masked only when a view shows it
would still sit on disk. These tests write through the log store and read
the stored line back from the file itself, so they fail when masking moves
to display time only. The fake secrets are built from parts so no scanner
mistakes this file for a leak.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import make_record
from dev_org.core.observe.log.log_door import FileLogStore

if TYPE_CHECKING:
    from pathlib import Path

_TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
_KEY = "sk-" + "proj" + "Zz9Yy8Xx7Ww6Vv5Uu4Tt3"
_CONNECTION = "postgres://" + "deploy:hunter2" + "@db.internal:5432/devorg"
_SECRETS = (_TOKEN, _KEY, _CONNECTION)


def _stored_line(place: Path) -> str:
    """The one line the store wrote to its file, as raw text."""
    lines = (place / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    return lines[0]


def test_log_r31_a_token_key_and_connection_string_are_stored_redacted(tmp_path: Path) -> None:
    """LOG-R31: no stored record holds a token, a key or a connection string."""
    detail = f"push refused with {_TOKEN}; model said {_KEY}; db at {_CONNECTION}"
    record = make_record(
        "pr.blocked",
        "dev-org",
        {"pr": 7, "reason": "checks_failed", "detail": {"said": detail}},
        issue=5591,
        text=detail,
    )

    FileLogStore(tmp_path, under_test=True).append(record)

    line = _stored_line(tmp_path)
    leaked = [secret for secret in _SECRETS if secret in line]
    assert leaked == []
    stored = json.loads(line)
    assert stored["payload"]["detail"]["said"].count("[REDACTED]") == len(_SECRETS)
    assert stored["text"].count("[REDACTED]") == len(_SECRETS)


def test_log_r31_an_engine_error_keeps_its_facts_and_loses_the_key(tmp_path: Path) -> None:
    """LOG-R31 with LOG-R25: a provider's error text loses its key, not its model, kind or attempt."""
    payload = {
        "model": "gpt-5.5",
        "provider": "openai",
        "kind": "invalid_request",
        "status": "401",
        "error": f"401 Incorrect API key provided: {_KEY}",
        "gave_up": True,
    }
    record = make_record(
        "session.engine_error", "dev-org", payload, issue=5591, attempt=2, claimed=("error",)
    )

    FileLogStore(tmp_path, under_test=True).append(record)

    line = _stored_line(tmp_path)
    assert _KEY not in line
    stored = json.loads(line)
    assert stored["payload"]["error"] == "401 Incorrect API key provided: [REDACTED]"
    kept = (stored["payload"]["model"], stored["payload"]["kind"], stored["attempt"])
    assert kept == ("gpt-5.5", "invalid_request", 2)
