"""What the GitHub adapter reads from a recorded project answer (issue #2373).

The answer below is shaped like GitHub's own: cards out of number order, a
card with no column, a draft card (no issue behind it), a closed issue's card
and field values the board does not use. The test pins the snapshot so that
splitting ``read_board`` into steps cannot change what it returns.
"""

from __future__ import annotations

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.model.board.board_states import BoardCard, BoardSnapshot, BoardUnreadableError


def _card(number: int | None, *values: dict[str, object]) -> dict[str, object]:
    content: dict[str, object] = {} if number is None else {"number": number}
    return {"id": f"I_{number}", "content": content, "fieldValues": {"nodes": list(values)}}


def _status(name: str) -> dict[str, object]:
    return {"name": name, "field": {"name": "Status"}}


def _now(text: str) -> dict[str, object]:
    return {"text": text, "field": {"name": "Now"}}


_RECORDED = {
    "repository": {
        "projectV2": {
            "id": "PVT_1",
            "shortDescription": "1 needs you",
            "fields": {
                "nodes": [
                    {"id": "F_title", "name": "Title"},
                    {
                        "id": "F_status",
                        "name": "Status",
                        "options": [{"id": "o1", "name": "Ready"}, {"id": "o2", "name": "Done"}],
                    },
                    {"id": "F_now", "name": "Now"},
                ]
            },
            "items": {
                "nodes": [
                    _card(12, _status("Ready"), _now("ready")),
                    _card(None, _status("Ready")),
                    _card(3),
                    _card(7, _now("waiting"), {"text": "x", "field": {"name": "Title"}}, {}),
                    _card(5, _status("Done"), _now("closed")),
                ]
            },
        }
    }
}


def _adapter(monkeypatch: pytest.MonkeyPatch, tmp_path, answer: object) -> tuple[GitHubAdapter, list[object]]:
    adapter = GitHubAdapter(app_id=1, private_key_path=tmp_path / "unused.pem", repo="o/r", project_number=7)
    calls: list[object] = []

    def recorded(_query: str, variables: object = None) -> object:
        calls.append(variables)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(adapter, "_graphql", recorded)
    return adapter, calls


def test_read_board_returns_the_recorded_project_as_a_snapshot(monkeypatch, tmp_path):
    adapter, calls = _adapter(monkeypatch, tmp_path, _RECORDED)

    snapshot = adapter.read_board()

    assert snapshot == BoardSnapshot(
        columns=("Ready", "Done"),
        cards=(
            BoardCard(number="3", column="", now=""),
            BoardCard(number="5", column="Done", now="closed"),
            BoardCard(number="7", column="", now="waiting"),
            BoardCard(number="12", column="Ready", now="ready"),
        ),
        short_description="1 needs you",
    )
    assert calls == [{"owner": "o", "name": "r", "number": 7}]


def test_read_board_of_a_project_without_a_status_field_has_no_columns(monkeypatch, tmp_path):
    answer = {"repository": {"projectV2": {"id": "PVT_1", "items": {"nodes": [_card(4)]}}}}
    adapter, _ = _adapter(monkeypatch, tmp_path, answer)

    snapshot = adapter.read_board()

    assert snapshot == BoardSnapshot(
        columns=(), cards=(BoardCard(number="4", column="", now=""),), short_description=""
    )


def test_read_board_turns_a_failed_read_into_an_unreadable_board(monkeypatch, tmp_path):
    adapter, _ = _adapter(monkeypatch, tmp_path, RuntimeError("github is down"))

    with pytest.raises(BoardUnreadableError, match="github is down"):
        adapter.read_board()
