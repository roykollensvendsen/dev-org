"""The log masks a secret before it writes an event (LOG-R31, issue #5582).

Before, only the transcript readers masked secrets, so a key a provider
echoed back in an error was stored in the log for good.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import FileLogStore, LogRecord, make_record

if TYPE_CHECKING:
    from pathlib import Path

FAKE_KEY = "sk-fakeFAKEfake0123456789abcdef"
ECHOED = "tok-3f9a1c7e5b"


def _engine_error(error: str) -> LogRecord:
    payload = {
        "model": "deepseek-chat",
        "provider": "deepseek",
        "kind": "invalid_request",
        "status": "401",
        "error": error,
        "gave_up": True,
    }
    return make_record(
        "session.engine_error",
        "dev-org",
        payload,
        issue=5582,
        attempt=2,
        claimed=("error",),
        text="deepseek deepseek-chat: invalid request, 401",
    )


def _raw(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _break_store(store: FileLogStore) -> None:
    """Make the store file a folder, so the record is kept instead (LOG-R2)."""
    store.store_path.mkdir(parents=True)


def test_a_secret_under_a_key_or_in_a_text_is_masked_in_store_and_kept_copy(tmp_path: Path) -> None:
    detail = {"api_key": ECHOED, "error": f"the key {FAKE_KEY} was refused"}
    record = make_record(
        "delivery.refused",
        "dev-org",
        {"reason": "not_set_up", "detail": detail},
        issue=5582,
        text=f"a check of dev-org doctor fails: token={ECHOED}",
        details=(f"Authorization: Bearer {ECHOED}",),
    )
    stored = FileLogStore(tmp_path / "ok", under_test=True).append(record)
    broken = FileLogStore(tmp_path / "broken", under_test=True)
    _break_store(broken)
    kept = broken.append(record)
    for written, path in ((stored, tmp_path / "ok" / "events.jsonl"), (kept, broken.kept_path)):
        assert written.payload["detail"] == {
            "api_key": "[REDACTED]",
            "error": "the key [REDACTED] was refused",
        }
        assert written.text == "a check of dev-org doctor fails: [REDACTED]"
        assert written.details == ("Authorization: [REDACTED]",)
        raw = _raw(path)
        assert raw, path
        assert FAKE_KEY not in raw
        assert ECHOED not in raw


def test_an_engine_error_keeps_its_model_kind_and_attempt_with_the_key_masked(tmp_path: Path) -> None:
    store = FileLogStore(tmp_path, under_test=True)
    store.append(_engine_error(f"401 Incorrect API key provided: {FAKE_KEY}"))
    (read,) = store.read_all()
    assert read.payload["error"] == "401 Incorrect API key provided: [REDACTED]"
    assert read.payload["model"] == "deepseek-chat"
    assert read.payload["kind"] == "invalid_request"
    assert read.attempt == 2
    assert FAKE_KEY not in _raw(store.store_path)


def test_a_record_without_a_secret_is_written_field_for_field_as_before(tmp_path: Path) -> None:
    record = _engine_error("400 Bad Request: the model does not exist")
    store = FileLogStore(tmp_path, under_test=True)
    stored = store.append(record)
    line = json.loads(_raw(store.store_path))
    expected = {**record.to_dict(), "seq": stored.seq, "recorded_at": stored.recorded_at}
    assert line == expected
    assert stored.payload == record.payload
    assert (stored.text, stored.details) == (record.text, record.details)
