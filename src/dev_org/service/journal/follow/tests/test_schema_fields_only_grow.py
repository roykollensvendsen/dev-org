"""A ``--json`` document loses no field within one schema version (issue #5922).

CLI-R36 lets a version only gain fields. ``schema_fields.json`` keeps, for each
document a command prints with ``--json``, every field and its JSON type as main
gives them. A field inside a list is written ``items[].issue``. A document is
named by its ``schema``; a view without one by its ``format`` and ``view``.
Run with ``DEV_ORG_GROW_SCHEMA_FIELDS=1`` to add the new fields to the list.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import warnings
from typing import cast

import pytest
from tests import test_cli_status

from dev_org import cli
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.core.observe.flow.flow.tests.test_json_schema_names import NOW, _losses_trace
from dev_org.entries.commands import losses as losses_command
from dev_org.entries.commands import set_aside as set_aside_command
from dev_org.entries.commands import who as who_command
from dev_org.entries.commands.status import show_object
from dev_org.model.backlog.set_aside import SET_ASIDE_EVENT
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.journal.follow import needs as follow_needs

KEPT = (pathlib.Path(__file__).resolve().parents[6] / "tests") / "schema_fields.json"
GROW = "DEV_ORG_GROW_SCHEMA_FIELDS"
HINT = f"run with {GROW}=1 to add them to tests/schema_fields.json"
_TYPES = {bool: "boolean", int: "integer", float: "number", str: "string", dict: "object", list: "array"}

Shape = dict[str, set[str]]
KeptLists = dict[str, dict[str, str]]

#: The board, log and clock of the status story, held for every test here.
story_env = test_cli_status.story_env


def _type_of(value: object) -> str:
    return "null" if value is None else _TYPES[type(value)]


def _add(shape: Shape, path: str, value: object) -> None:
    shape.setdefault(path, set()).add(_type_of(value))
    _walk(value, path, shape)


def _walk(value: object, at: str, shape: Shape) -> None:
    """Record every field below ``value`` with the types it was seen with."""
    if isinstance(value, dict):
        for name, inner in value.items():
            _add(shape, f"{at}.{name}" if at else str(name), inner)
    elif isinstance(value, list):
        for item in value:
            _walk(item, f"{at}[]", shape)


def shape_of(document: dict[str, object]) -> dict[str, str]:
    """Each field of ``document`` with its types, as the kept list writes them."""
    shape: Shape = {}
    _walk(document, "", shape)
    return {path: "|".join(sorted(types)) for path, types in sorted(shape.items())}


def document_name(document: dict[str, object]) -> str:
    """The name a document is kept under: its schema, or its view format and view."""
    if "schema" in document:
        return str(document["schema"])
    return f"{document['format']}:{document['view']}"


def _fits(kept: str, seen: str) -> bool:
    """Whether the types ``seen`` now are the type kept; unknown (null) fits any.

    A field kept only as ``null`` was unknown when main gave it, so any type fits.
    """
    allowed = set(kept.split("|"))
    if allowed == {"null"}:
        return True
    allowed |= {"null", "integer"} if "number" in allowed else {"null"}
    return set(seen.split("|")) <= allowed


def _changes(kept: dict[str, str], shape: dict[str, str]) -> list[str]:
    gone = [f"{path} is gone" for path in kept if path not in shape]
    turned = [
        f"{path} was {kind}, is now {shape[path]}"
        for path, kind in kept.items()
        if path in shape and not _fits(kind, shape[path])
    ]
    return gone + turned


def check(document: dict[str, object], lists: KeptLists) -> list[str]:
    """What ``document`` broke against its own list, and the fields it newly brings."""
    name = document_name(document)
    shape = shape_of(document)
    assert name in lists, f"{name}: no kept list; a new major version needs a list of its own, {HINT}"
    broken = [f"{name}: {change}" for change in _changes(lists[name], shape)]
    assert not broken, "fields lost within one schema version:\n" + "\n".join(broken)
    return [path for path in shape if path not in lists[name]]


def _kept() -> KeptLists:
    return cast("KeptLists", json.loads(KEPT.read_text(encoding="utf-8")))


def _grow(document: dict[str, object]) -> None:
    """Write ``document``'s new fields into the kept list."""
    lists = _kept()
    name = document_name(document)
    lists[name] = dict(sorted((shape_of(document) | lists.get(name, {})).items()))
    KEPT.write_text(json.dumps(dict(sorted(lists.items())), indent=2) + "\n", encoding="utf-8")


def assert_only_grows(document: dict[str, object]) -> None:
    """Fail when ``document`` lost a field; say how to add a new one to the list."""
    if os.environ.get(GROW):
        _grow(document)
    new = check(document, _kept())
    if new:
        warnings.warn(f"{document_name(document)}: new fields {', '.join(new)}; {HINT}", stacklevel=2)


# -- the documents main prints ------------------------------------------------


@pytest.fixture(autouse=True)
def held_world(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """A spend ledger of the test's own and no pull request held on GitHub."""
    monkeypatch.setattr(settings, "claude_spend_ledger", lambda: tmp_path / "spend.log")
    monkeypatch.setattr(settings, "claude_code_budget", lambda: 20.0)
    monkeypatch.setattr(follow_needs, "read_held_prs", lambda _repo=None: [])


def _printed(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, object]:
    assert cli.main([*argv, "--json"]) == 0
    return cast("dict[str, object]", json.loads(capsys.readouterr().out))


def test_status_and_needs_keep_their_fields(capsys: pytest.CaptureFixture[str]) -> None:
    """Criterion 1: ``status`` and ``needs`` keep every field of their lists."""
    for command in ("status", "needs"):
        assert_only_grows(_printed(capsys, command))


def test_show_keeps_its_fields(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Criterion 1: ``show --json`` keeps every field of ``dev-org.issue.v1``."""
    issue: dict[str, object] = {
        "external_id": "42",
        "title": "Prices",
        "labels": ["ready"],
        "body": "",
        "state": "open",
    }
    LocalBoard(tmp_path).save_issue("42", issue)
    monkeypatch.setattr(show_object, "_pull_request_member", lambda _issue: None)
    assert_only_grows(_printed(capsys, "show", "42", "--repo", f"local:{tmp_path}"))


def test_losses_keeps_its_fields(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Criterion 1: ``losses --json`` keeps every field of ``dev-org.losses.v1``."""
    _losses_trace(tmp_path)
    monkeypatch.setattr("dev_org.service.loop.service.CONFIG_DIR", tmp_path)
    assert losses_command.losses(argparse.Namespace(json=True, now=NOW)) == 0
    assert_only_grows(json.loads(capsys.readouterr().out))


def test_set_aside_keeps_its_fields(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Criterion 1: ``set-aside --json`` keeps every field of ``dev-org.set-aside.v1``."""
    payload = {"external_id": "GH-1", "cause": "split failed"}
    record = {"event_type": SET_ASIDE_EVENT, "occurred_at": NOW.isoformat(), "payload": payload}
    (tmp_path / "follow.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    issue = BoardIssue(external_id="GH-1", title="Issue 1", labels=frozenset({"stopped"}))
    monkeypatch.setattr("dev_org.service.loop.service.CONFIG_DIR", tmp_path)
    monkeypatch.setattr("dev_org.service.hosts.board_wiring.fetch_open_issues", lambda _repo: [issue])
    assert set_aside_command.set_aside(argparse.Namespace(repo="o/r", json=True, now=NOW)) == 0
    assert_only_grows(json.loads(capsys.readouterr().out))


def test_who_keeps_its_fields() -> None:
    """Criterion 1: ``who --json`` keeps every field of ``dev-org.who.v1``."""
    root = pathlib.Path(__file__).resolve().parents[6]
    assert_only_grows(who_command.report(["src/dev_org/cli.py", "nowhere.txt"], root))


def test_every_kept_list_names_a_document_main_prints() -> None:
    """Criterion 1: each list is named ``dev-org.<name>.v<major>`` and holds its schema field."""
    for name, fields in _kept().items():
        assert re.fullmatch(r"dev-org\.[a-z-]+\.v\d+(:[a-z-]+)?", name), name
        assert fields, f"{name}: an empty list keeps nothing"


# -- the rule itself, on a made-up document -----------------------------------

MADE_UP_FIELDS = {"schema": "string", "total": "integer", "rows": "array", "rows[].name": "string"}
MADE_UP = {"dev-org.made-up.v1": MADE_UP_FIELDS}


def _made_up(**fields: object) -> dict[str, object]:
    return {"schema": "dev-org.made-up.v1", "total": 1, "rows": [{"name": "a"}]} | fields


def test_a_lost_or_retyped_field_fails_by_schema_and_name() -> None:
    """Criterion 2: dropping a field or changing its type names the schema and the field."""
    with pytest.raises(AssertionError, match=r"dev-org\.made-up\.v1: total is gone"):
        check({"schema": "dev-org.made-up.v1", "rows": []}, MADE_UP)
    with pytest.raises(AssertionError, match=r"made-up\.v1: rows\[\]\.name was string, is now integer"):
        check(_made_up(rows=[{"name": 3}]), MADE_UP)


def test_a_new_field_passes_and_unknown_is_never_a_change() -> None:
    """Criterion 2: a new field is reported as new, and ``null`` for a kept field passes."""
    assert check(_made_up(extra=True, total=None), MADE_UP) == ["extra"]


def test_a_new_field_tells_how_to_add_it(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """Criterion 2: the message for a new field names the switch that adds it, and the switch does."""
    kept = tmp_path / "fields.json"
    kept.write_text(json.dumps(MADE_UP), encoding="utf-8")
    monkeypatch.setattr(f"{__name__}.KEPT", kept)
    with pytest.warns(UserWarning, match=r"new fields extra; run with DEV_ORG_GROW_SCHEMA_FIELDS=1"):
        assert_only_grows(_made_up(extra=1))
    monkeypatch.setenv(GROW, "1")
    assert_only_grows(_made_up(extra=1))
    assert json.loads(kept.read_text(encoding="utf-8"))["dev-org.made-up.v1"]["extra"] == "integer"


def test_a_new_major_version_is_checked_against_its_own_list() -> None:
    """Criterion 3: a ``v2`` document is never held to the ``v1`` list."""
    v2 = {"schema": "dev-org.made-up.v2", "count": 1}
    with pytest.raises(AssertionError, match=r"dev-org\.made-up\.v2: no kept list; a new major version"):
        check(v2, MADE_UP)
    lists = MADE_UP | {"dev-org.made-up.v2": {"schema": "string", "count": "integer"}}
    assert check(v2, lists) == []
    with pytest.raises(AssertionError, match=r"dev-org\.made-up\.v2: count is gone"):
        check({"schema": "dev-org.made-up.v2"}, lists)
