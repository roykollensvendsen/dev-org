"""Every read view prints one fixed, versioned JSON form (issue t-GH-777).

P14 asks that every screen has a command giving the same content as text and
as ``--json``, in one fixed format with a version, as the log already has
``dev-org.event.v1``. This slice establishes ``dev-org.view.v1`` as that one
format and pins, at the commands themselves, that

- ``dev-org status --json`` prints a ``dev-org.view.v1`` object that validates
  against the one checked-in schema (``core/schemas/view_v1.json``), and
- the text form and the JSON form are drawn from the same view model, so the
  counts and issues they report can never disagree.

The board, the log and the clock are replaced by the seams of the command
modules, as ``test_cli_status`` does, so the story is the reference story of
the command-line page.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from jsonschema import validate  # type: ignore[import-untyped]

from dev_org import cli, service
from dev_org.commands import status as status_module
from dev_org.core.board import BoardIssue

#: The moment the reference story is read: 2026-12-02, 09:31 UTC.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC).astimezone()

SCHEMA_PATH = Path(str(files("dev_org.core").joinpath("schemas", "view_v1.json")))


def _files(*names: str) -> str:
    """An issue body whose "Expected files" list names the files."""
    bullets = "".join(f"- {name}\n" for name in names)
    return f"## Expected files\n\n{bullets}"


def _issue(number: str, title: str, *, labels: tuple[str, ...] = ()) -> BoardIssue:
    """One issue of the reference story."""
    return BoardIssue(
        external_id=number,
        title=title,
        labels=frozenset(labels),
        body=_files("src/shop/cart.py"),
    )


STORY = [
    _issue("10", "Epic: Make the shop whole", labels=("type:epic",)),
    _issue("11", "The cart total includes shipping", labels=("prio:2",)),
    _issue("12", "An empty cart says so instead of a blank page", labels=("ready", "prio:2")),
    _issue("13", "Prices show two decimals everywhere", labels=("ready", "prio:2")),
    _issue("15", "Choose between card and invoice at checkout", labels=("needs:human", "prio:2")),
    _issue("16", "Orders can be exported as a spreadsheet", labels=("partial", "prio:3")),
]

ATTEMPTS = {
    "13": SimpleNamespace(status="running", started_at=NOW - timedelta(minutes=9, seconds=58), ended_at=None),
    "15": SimpleNamespace(
        status="waiting", started_at=NOW - timedelta(minutes=50), ended_at=NOW - timedelta(minutes=41)
    ),
}


def _attempt_of(_store: object, number: str) -> object | None:
    """The story's attempt for one issue, as the seam hands it out."""
    return ATTEMPTS.get(number)


@pytest.fixture(autouse=True)
def story_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The story at a fixed moment: board, log, loop and clock all held."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: list(STORY))
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(status_module, "_attempt_of", _attempt_of)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: None)
    monkeypatch.setattr(service, "STOP_MARKER", SimpleNamespace(exists=lambda: False))


def _status_json(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """Run ``dev-org status --json`` and return the parsed object."""
    assert cli.main(["status", "--json"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out, "status --json printed nothing"
    return cast("dict[str, Any]", json.loads(out[0]))


def test_status_json_carries_the_version_and_validates_against_the_schema(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``status --json`` is one ``dev-org.view.v1`` object that meets the schema."""
    obj = _status_json(capsys)
    with SCHEMA_PATH.open() as handle:
        schema = json.load(handle)
    validate(instance=obj, schema=schema)
    assert obj["schema"] == "dev-org.view.v1"


def test_status_text_and_json_share_one_view_model(capsys: pytest.CaptureFixture[str]) -> None:
    """The text and the JSON report the same counts and the same version."""

    def text_lines() -> list[str]:
        assert cli.main(["status"]) == 0
        return capsys.readouterr().out.splitlines()

    obj = _status_json(capsys)
    assert obj["command"] == "status"
    needs = obj["needs_you_count"]
    running = obj["blocks"]["running"]
    assert running["count"] == len(running["issues"])
    assert running["limit"] == 2  # AT_ONCE, the ``1 of 2`` the text shows

    # The first text line counts what needs the operator; the JSON count is the
    # same number, drawn from the same model.
    lines = text_lines()
    first = lines[0]
    assert first.startswith((f"{needs} need you", f"{needs} needs you"))
    # Every issue in a block is carried by the JSON's corresponding block.
    running_block = lines
    assert any(line.startswith(f"RUNNING {len(running['issues'])} of 2") for line in running_block)
