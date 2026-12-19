"""``dev-org needs`` lists the pull requests held for the operator (issue #1421).

The Needs you screen of ``dev-org top`` shows every open pull request labelled
``needs:human`` (issue #1419); the command line gives the same list, as text
and as JSON. The board, log and clock are held by the overview's own story,
and the held pull requests come from a stand-in for GitHub.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import TYPE_CHECKING

from tests.test_cli_status import NOW, story_env  # noqa: F401 - the held board, log and clock

from dev_org import cli
from dev_org.commands import needs as needs_module
from dev_org.commands import status as status_module
from dev_org.commands.status import gather as status_gather
from dev_org.follow import needs as held_module

if TYPE_CHECKING:
    import pytest

HELD = {
    "number": 1415,
    "title": "Try the new board colours",
    "labels": [{"name": "needs:human"}],
    "createdAt": (NOW - timedelta(hours=1, minutes=30)).isoformat(),
}
ALSO_HELD = {
    "number": 1418,
    "title": "A wider log pane",
    "labels": [{"name": "needs:human"}, {"name": "type:feature"}],
    "createdAt": NOW.isoformat(),
}
NOT_HELD = {
    "number": 1416,
    "title": "Ordinary",
    "labels": [{"name": "type:feature"}],
    "createdAt": (NOW - timedelta(minutes=5)).isoformat(),
}


def _board_with(monkeypatch: pytest.MonkeyPatch, prs: list[dict[str, object]]) -> list[str]:
    """Stand GitHub's open pull requests in, and record which repository was asked."""
    asked: list[str] = []

    def read(repo: str | None = None) -> list[dict[str, object]]:
        asked.append(str(repo))
        return list(prs)

    monkeypatch.setattr(held_module, "read_held_prs", read)
    return asked


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    assert cli.main(["needs", *argv]) == 0
    return capsys.readouterr().out


def test_needs_lists_every_held_pr_with_number_title_and_wait(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _board_with(monkeypatch, [HELD, ALSO_HELD, NOT_HELD])
    lines = _run(capsys).splitlines()
    assert "HELD FOR YOU 2" in lines
    assert "PR #1415 Try the new board colours" in lines
    assert "PR #1418 A wider log pane" in lines
    assert not any("#1416" in line for line in lines)
    assert "  held for you to try, waiting 1h 30m" in lines
    assert "  held for you to try, waiting 0m" in lines
    # The issues that wait still come first, and the board asked is the overview's own.
    assert lines[0].startswith("NEEDS YOU ")
    assert needs_module.NOTHING_WAITS not in lines
    assert asked == [status_module.read_overview([]).repo]


def test_needs_json_gives_the_held_prs_as_objects(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _board_with(monkeypatch, [HELD, NOT_HELD])
    document = json.loads(_run(capsys, "--json"))
    assert document["view"] == "needs"
    assert document["held"] == [
        {
            "pr": 1415,
            "title": "Try the new board colours",
            "why": held_module.HELD_WHY,
            "waiting_minutes": 90,
        }
    ]


def test_needs_says_nothing_waits_when_nothing_does(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status_gather, "_board", lambda _repo: [])
    _board_with(monkeypatch, [NOT_HELD])
    lines = _run(capsys).splitlines()
    assert lines[-1] == needs_module.NOTHING_WAITS
    assert not any(line.startswith("HELD FOR YOU") for line in lines)
    assert json.loads(_run(capsys, "--json"))["held"] == []
