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
from dev_org.entries.commands import graph as graph_module
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue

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


# --------------------------------------------------------------------------
# ``dev-org graph --detail <issue>``: one issue's card (issue #1251)
# --------------------------------------------------------------------------

_AT = datetime(2026, 12, 17, 8, 30, tzinfo=UTC)


def _event(event_type: str, task: str, payload: dict[str, object], minute: int) -> Event:
    return Event(
        id=f"e-{task}-{minute}",
        event_type=event_type,
        organization_id="o",
        project_id="p",
        task_id=task,
        attempt_id=f"a-{task}",
        source="claude",
        occurred_at=_AT.replace(minute=minute),
        payload=payload,
    )


def _detail_store() -> InMemoryStore:
    """Issue 2 is in work; issue 4's pull request is blocked by a conflict."""
    store = InMemoryStore()
    store.save_dependency_graph(_EDGES)
    for number, status in ((2, "running"), (4, "completed")):
        task = f"t-GH-{number}"
        store.save_task(
            Task(id=task, organization_id="o", project_id="p", external_id=str(number), title="t")
        )
        store.save_attempt(
            Attempt(id=f"a-{task}", task_id=task, status=status, agent_id="worker-2", started_at=_AT)  # type: ignore[arg-type]
        )
    store.append_event(_event("session.started", "t-GH-2", {"lane": "1"}, 31))
    store.append_event(_event("pr.opened", "t-GH-4", {"pr": 77}, 32))
    store.append_event(
        _event("pr.blocked", "t-GH-4", {"pr": 77, "reason": "conflict", "detail": "main moved"}, 40)
    )
    return store


def _detail(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], number: str
) -> tuple[int, str, str]:
    _stand_ins(monkeypatch, _EDGES)
    store = _detail_store()
    monkeypatch.setattr(status_module, "_store", lambda: store)
    code = cli.main(["graph", "--detail", number])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_detail_says_why_a_waiting_issue_waits(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _err = _detail(monkeypatch, capsys, "3")
    assert code == 0
    assert "issue:        #3 issue 3" in out
    assert "priority:     none" in out
    assert "labels:       none" in out
    assert "state:        waiting" in out
    reason = next(line for line in out.splitlines() if line.startswith("reason:"))
    assert reason.removeprefix("reason:").strip() not in {"", "none"}
    assert "waits for:    #2" in out
    assert "delivery:     none" in out
    assert "last event:   none" in out
    assert "pull request: none" in out


def test_detail_names_the_delivery_holding_an_issue_in_work(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _err = _detail(monkeypatch, capsys, "2")
    assert code == 0
    assert "state:        in work" in out
    assert "reason:       running" in out
    assert "waits for:    #1" in out
    assert "delivery:     attempt a-t-GH-2 (running) by worker-2, started 2026-12-17 08:30 UTC" in out
    assert "last event:   session.started at 2026-12-17 08:31 UTC" in out


def test_detail_shows_a_conflicted_pull_request_with_its_link(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _err = _detail(monkeypatch, capsys, "4")
    assert code == 0
    assert "state:        problem" in out
    assert "delivery:     none" in out
    assert "last event:   pr.blocked at 2026-12-17 08:40 UTC" in out
    assert (
        "pull request: #77 blocked (conflict: main moved)  https://github.com/roykollensvendsen/dev-org/pull/77"
        in out
    )


def test_detail_of_an_issue_that_does_not_exist_fails_clearly(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _detail(monkeypatch, capsys, "99")
    assert code == 1
    assert out == ""
    assert "issue #99 is not an open issue on the board" in err


def test_detail_says_unknown_when_there_is_no_log(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stand_ins(monkeypatch, _EDGES)
    monkeypatch.setattr(status_module, "_store", lambda: None)
    assert cli.main(["graph", "--detail", "#3"]) == 0
    out = capsys.readouterr().out
    assert "delivery:     unknown" in out
    assert "last event:   unknown" in out
    assert "pull request: unknown" in out
