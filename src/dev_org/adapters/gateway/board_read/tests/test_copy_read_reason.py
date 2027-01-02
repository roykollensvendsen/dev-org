"""A board read from the kept copy says why the live read failed (issue #6845)."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.board_read import kept_copy, reads
from dev_org.foundation.state import forms
from dev_org.model.board.board import BoardIssue
from dev_org.model.contracts.delivery_error import GITHUB_UNREACHABLE

if TYPE_CHECKING:
    from collections.abc import Callable

#: A long gh error whose cause sits at its end, as gh writes it.
_STDERR = "x" * 300 + " HTTP 401: Bad credentials (https://api.github.com/graphql)"


def _failing_runner() -> Callable[..., subprocess.CompletedProcess[str]]:
    """A stand-in gh runner whose live board read fails with a bad token."""

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, "", _STDERR)

    return run


def _copy_records() -> list[dict[str, object]]:
    """The ``board.read_from_copy`` records on the follow trace."""
    path = forms.config_dir() / "follow.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    records = [json.loads(line) for line in lines if line.strip()]
    return [record for record in records if record.get("event_type") == "board.read_from_copy"]


def test_a_read_from_the_copy_names_the_failed_reads_reason_and_message() -> None:
    kept_copy.keep([BoardIssue(external_id="4", title="Four")])

    reads.fetch_open_issues("o/r", run=_failing_runner())

    payload = _copy_records()[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["reason"] == GITHUB_UNREACHABLE
    assert len(payload["error"]) == kept_copy.ERROR_TAIL_CHARS
    assert payload["error"].endswith("HTTP 401: Bad credentials (https://api.github.com/graphql)")


def test_one_failed_read_writes_one_record() -> None:
    kept_copy.keep([BoardIssue(external_id="4", title="Four")])

    reads.fetch_open_issues("o/r", run=_failing_runner())

    assert len(_copy_records()) == 1
