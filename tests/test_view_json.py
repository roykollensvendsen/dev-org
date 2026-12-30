"""Every read view gives JSON in one fixed, versioned format (P14, issue #777).

``dev-org status``, ``show``, ``needs`` and ``places`` each print ``--json``
as a ``dev-org.view.v1`` document with the format named in it, and every
document validates against the one checked-in schema. The text and the JSON
of a view are drawn from the same view model, so each fact one names the
other names too. The board, log and clock are held by the reference story of
the overview's own tests.
"""

from __future__ import annotations

import json
import pathlib
from datetime import timedelta
from types import SimpleNamespace

import jsonschema
import pytest
from tests.test_cli_status import NOW, story_env  # noqa: F401 - the held board, log and clock

from dev_org import cli, cli_view, settings
from dev_org.commands import places as places_module
from dev_org.commands import status as status_module
from dev_org.commands.status import show_object
from dev_org.follow import needs as follow_needs
from dev_org.gateway.local import LocalBoard
from dev_org.state import InMemoryStore

SCHEMA_PATH = pathlib.Path(cli.__file__).parent / "schemas" / "dev-org.view.v1.json"


@pytest.fixture
def validator() -> jsonschema.Draft202012Validator:
    """The one checked-in schema every view's JSON answers to."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


@pytest.fixture(autouse=True)
def no_spend_ledger(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """A spend ledger of the test's own, with a cap of 20 USD a window."""
    ledger = tmp_path / "claude-code-spend.log"
    monkeypatch.setattr(settings, "claude_spend_ledger", lambda: ledger)
    monkeypatch.setattr(settings, "claude_code_budget", lambda: 20.0)
    return ledger


@pytest.fixture(autouse=True)
def no_held_prs(monkeypatch: pytest.MonkeyPatch) -> None:
    """No pull request held on GitHub, so ``needs`` never asks the real board."""
    monkeypatch.setattr(follow_needs, "read_held_prs", lambda _repo=None: [])


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    assert cli.main(list(argv)) == 0
    return capsys.readouterr().out


def _json(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, object]:
    return json.loads(_run(capsys, *argv, "--json"))


def _valid(validator: jsonschema.Draft202012Validator, document: dict[str, object], view: str) -> None:
    errors = sorted(validator.iter_errors(document), key=str)
    assert not errors, "\n".join(error.message for error in errors)
    assert document["format"] == cli_view.VIEW_FORMAT == "dev-org.view.v1"
    assert document["view"] == view


def _issues_of(items: object) -> set[int]:
    assert isinstance(items, list)
    return {int(item["issue"]) for item in items}


# -- criterion 1 and 2: status ----------------------------------------------


def test_status_json_is_a_view_v1_document_with_the_same_issues_as_its_text(
    capsys: pytest.CaptureFixture[str], validator: jsonschema.Draft202012Validator
) -> None:
    document = _json(capsys, "status")
    _valid(validator, document, "status")
    text = _run(capsys, "status")
    blocks = document["blocks"]
    assert isinstance(blocks, dict)
    named = set()
    for name in ("running", "checking", "next", "today"):
        named |= _issues_of(blocks[name]["items"])
    needs = document["needs_you"]
    assert isinstance(needs, dict)
    named |= _issues_of(needs["items"])
    # The epic #10 is in no block; every other issue of the story is in one.
    assert named == {11, 12, 13, 14, 15, 16, 17}
    for number in named:
        assert f"#{number} " in text
    assert f"NEEDS YOU {needs['count']}" in text
    assert f"RUNNING {len(blocks['running']['items'])} of {blocks['running']['at_once']}" in text


def test_status_text_and_json_are_drawn_from_one_view_model() -> None:
    overview = status_module.read_overview([])
    lines = status_module.overview_lines(overview)
    document = status_module.overview_document(overview)
    assert document["read_at"] == cli_view.moment_iso(NOW)
    for entry in overview.blocks["needs_you"]:
        item = status_module.entry_document(entry, overview)
        for command in item["commands"]:
            assert f"  {command}" in lines


# -- criterion 1 and 2: needs -----------------------------------------------


def test_needs_json_is_a_view_v1_document_and_its_text_is_the_needs_you_block(
    capsys: pytest.CaptureFixture[str], validator: jsonschema.Draft202012Validator
) -> None:
    document = _json(capsys, "needs")
    _valid(validator, document, "needs")
    assert _issues_of(document["items"]) == {15, 16}
    text = _run(capsys, "needs").splitlines()
    overview = status_module.read_overview([])
    assert text == status_module.needs_you_lines(overview)
    assert text[0] == f"NEEDS YOU {document['count']}"
    for item in document["items"]:
        for command in item["commands"]:
            assert f"  {command}" in text


# -- criterion 1 and 2: show ------------------------------------------------


def test_show_json_is_a_view_v1_document_and_names_what_its_text_names(
    capsys: pytest.CaptureFixture[str],
    validator: jsonschema.Draft202012Validator,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    LocalBoard(tmp_path).save_issue(
        "42",
        {
            "external_id": "42",
            "title": "Prices show two decimals everywhere",
            "labels": ["ready", "prio:2"],
            "body": "",
            "state": "open",
        },
    )
    monkeypatch.setattr(show_object, "_pull_request_member", lambda _issue: None)
    monkeypatch.setattr("dev_org.commands.status.show_gather._store", InMemoryStore)
    repo = f"local:{tmp_path}"
    document = _json(capsys, "show", "42", "--repo", repo)
    _valid(validator, document, "issue")
    assert document["schema"] == "dev-org.issue.v1"
    assert document["issue"] == 42
    text = _run(capsys, "show", "42", "--repo", repo)
    # The text form is drawn from the same issue object as the JSON.
    assert text.startswith("#42")
    assert f"priority     {document['priority']}" in text
    for label in document["labels"]:
        assert str(label) in text


# -- criterion 1, 2 and 3: places -------------------------------------------


def test_places_names_the_hub_and_a_machine_elsewhere_with_lanes_and_spend(
    capsys: pytest.CaptureFixture[str],
    validator: jsonschema.Draft202012Validator,
    monkeypatch: pytest.MonkeyPatch,
    no_spend_ledger: pathlib.Path,
) -> None:
    no_spend_ledger.write_text(
        f"{(NOW - timedelta(hours=1)).isoformat()} 3.5000\n{(NOW - timedelta(hours=9)).isoformat()} 7.0000\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(places_module, "hub_spend", _spend_at_story_time(places_module.hub_spend))
    # #13 runs on a rented machine at the place "targon"; a second running
    # issue, #17, runs on the hub.
    monkeypatch.setattr(status_module, "_attempt_of", _with_running_17)
    nodes = {"13": "targon›tdx-1", "17": None}
    monkeypatch.setattr(
        status_module,
        "_lane_facts",
        lambda _store, attempt: (True, "lane-1", "claude-code", nodes[attempt.issue], None, None),
    )
    document = _json(capsys, "places")
    _valid(validator, document, "places")
    by_name = {place["name"]: place for place in document["places"]}
    assert set(by_name) == {"hub", "targon›tdx-1"}
    assert by_name["hub"]["lanes"] == {"busy": 1, "at_once": 2}
    assert by_name["hub"]["issues"] == [17]
    assert by_name["hub"]["spend"] == {"spent_usd": 3.5, "cap_usd": 20.0, "window_hours": 5}
    assert by_name["targon›tdx-1"]["lanes"]["busy"] == 1
    text = _run(capsys, "places").splitlines()
    assert text[0] == "PLACES 2"
    assert "hub  1 of 2 lanes busy  #17" in text
    assert "  spent 3.50 USD in 5h, cap 20.00 USD" in text
    assert "targon›tdx-1  1 lanes busy  #13" in text


def test_a_bare_machine_name_is_put_under_a_place() -> None:
    assert places_module.where_of(None) == "hub"
    assert places_module.where_of("targon›tdx-1") == "targon›tdx-1"
    assert places_module.where_of("tdx-1") == "remote›tdx-1"


def _spend_at_story_time(real):
    return lambda _now: real(NOW)


def _with_running_17(_store: object, number: str) -> object | None:
    from tests.test_cli_status import ATTEMPTS  # noqa: PLC0415 - the story's own attempts

    attempt = ATTEMPTS.get(number)
    if number == "17":
        attempt = SimpleNamespace(status="running", started_at=NOW - timedelta(minutes=3), ended_at=None)
    if attempt is None:
        return None
    return SimpleNamespace(**vars(attempt), issue=number)
