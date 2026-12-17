"""``dev-org graph``: the backlog's dependency graph, one state per issue.

The board and the store are stand-ins, and the status view's classifier is
replaced by one that names each issue's state, so the test checks the
command's own work: the order, the marks, the circle, the plain output and
the JSON document.
"""

from __future__ import annotations

import json
import pathlib
import re
from datetime import UTC, datetime

import jsonschema
import pytest

from dev_org import cli
from dev_org.commands import graph as graph_module
from dev_org.commands import status as status_module
from dev_org.core.board import BoardIssue
from dev_org.state.store import InMemoryStore

SCHEMA_PATH = pathlib.Path(cli.__file__).parent / "schemas" / "dev-org.view.v1.json"

ESCAPE = re.compile(r"\x1b\[")

#: The status state each stand-in issue is in, as ``dev-org status`` would say.
_STATUS = {1: "done", 2: "running", 3: "waiting", 4: "failed", 5: "ready", 6: "ready"}


def _issues() -> list[BoardIssue]:
    return [BoardIssue(external_id=str(n), title=f"issue {n}") for n in _STATUS]


def _stand_ins(monkeypatch: pytest.MonkeyPatch, edges: dict[int, tuple[int, ...]]) -> None:
    store = InMemoryStore()
    store.save_dependency_graph(edges)
    issues = _issues()

    def classify(given: list[BoardIssue], _store: object, *, now: datetime) -> dict[str, list[object]]:
        del now
        return {"next": [(issue, None, _STATUS[int(issue.external_id)]) for issue in given]}

    monkeypatch.setattr(status_module, "_board", lambda _repo: issues)
    monkeypatch.setattr(status_module, "_store", lambda: store)
    monkeypatch.setattr(status_module, "_classify", classify)
    monkeypatch.setattr(status_module, "_now", lambda: datetime(2026, 12, 17, 9, 0, tzinfo=UTC))


#: 3 waits on 2, 2 on 1; 5 and 6 wait on each other: a circle.
_EDGES: dict[int, tuple[int, ...]] = {3: (2,), 2: (1,), 4: (1,), 5: (6,), 6: (5,)}


def test_every_state_is_drawn_in_dependency_order(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stand_ins(monkeypatch, _EDGES)
    monkeypatch.setenv("NO_COLOR", "1")
    assert cli.main(["graph"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    order = [int(re.search(r"#(\d+)", line).group(1)) for line in lines if not line.startswith("circle")]  # type: ignore[union-attr]
    assert order.index(1) < order.index(2) < order.index(3)
    assert "v #1 delivered" in out
    assert "* #2 in work" in out
    assert ". #3 waiting   issue 3  waits on #2" in out
    assert "% #4 problem" in out
    assert "x #5 circle" in out


def test_a_circle_is_named_and_red_on_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    _stand_ins(monkeypatch, _EDGES)
    store = InMemoryStore()
    store.save_dependency_graph(_EDGES)
    facts = graph_module.build(_issues(), store)
    circles = facts["circles"]
    assert circles == [{"members": [5, 6, 5], "text": "#5 -> #6 -> #5"}]
    text = "\n".join(graph_module.lines(facts, colour=True, ascii_marks=False))
    assert "\x1b[31mcircle: #5 -> #6 -> #5\x1b[0m" in text
    assert "\x1b[31m✗\x1b[0m #6 circle" in text


def test_a_circle_the_board_proposes_is_drawn_even_when_the_store_refused_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stand_ins(monkeypatch, {})
    issues = [
        BoardIssue(external_id="5", title="a", body="## Depends on\n\n- #6\n"),
        BoardIssue(external_id="6", title="b", body="## Depends on\n\n- #5\n"),
    ]
    facts = graph_module.build(issues, InMemoryStore())
    assert [c["text"] for c in facts["circles"]] == ["#5 -> #6 -> #5"]


def test_a_pipe_gets_plain_marks_and_no_escape_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stand_ins(monkeypatch, _EDGES)
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert cli.main(["graph"]) == 0
    out = capsys.readouterr().out
    assert not ESCAPE.search(out)
    assert "circle: #5 -> #6 -> #5" in out
    assert all(ord(char) < 128 for char in out)


def test_json_is_one_view_document(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stand_ins(monkeypatch, _EDGES)
    assert cli.main(["graph", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    jsonschema.validate(document, json.loads(SCHEMA_PATH.read_text()))
    assert document["format"] == "dev-org.view.v1"
    assert document["view"] == "graph"
    states = {row["issue"]: row["state"] for row in document["issues"]}
    assert states == {1: "delivered", 2: "in work", 3: "waiting", 4: "problem", 5: "circle", 6: "circle"}


@pytest.mark.parametrize(
    ("status_state", "expected"),
    [
        ("ready", "waiting"),
        ("waiting", "waiting"),
        ("running", "in work"),
        ("quiet", "in work"),
        ("checking", "in work"),
        ("split", "problem"),
        ("failed", "problem"),
        ("died", "problem"),
        ("done", "delivered"),
    ],
)
def test_status_states_fold_into_graph_states(status_state: str, expected: str) -> None:
    assert graph_module.graph_state(status_state) == expected
