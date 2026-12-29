"""The record of what dev-org created, written by every delivery path (issue #5813, DEL-R36)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.state import forms
from dev_org.state.created_things import LOCAL_BRANCH, REMOTE_BRANCH, WORKING_COPY, CreatedThings

if TYPE_CHECKING:
    import pathlib


def _rows(state_dir: pathlib.Path) -> list[dict[str, str]]:
    """Every line of the record, oldest first; none when there is no record."""
    path = state_dir / "created.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_record_from_before_the_move_is_still_read() -> None:
    """The file's name, place and line form are unchanged, so old proof still counts."""
    state_dir = forms.state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "created.jsonl").write_text(
        '{"identifier": "devorg/11-cart", "issue": "11", "kind": "local-branch"}\n'
        "a line cut short\n"
        '{"identifier": "devorg/11-cart", "issue": "11", "kind": "remote-branch"}\n',
        encoding="utf-8",
    )
    created = CreatedThings(state_dir)

    assert created.owns(LOCAL_BRANCH, "11", "devorg/11-cart")
    assert created.owns(REMOTE_BRANCH, "11", "devorg/11-cart")
    assert not created.owns(LOCAL_BRANCH, "12", "devorg/11-cart")
    assert not created.owns(WORKING_COPY, "11", "devorg/11-cart")

    created.record(WORKING_COPY, "11", "/work/devorg/11-cart")
    assert created.owns(WORKING_COPY, "11", "/work/devorg/11-cart")
    assert created.owns(LOCAL_BRANCH, "11", "devorg/11-cart")
