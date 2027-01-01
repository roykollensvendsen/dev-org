"""Needs you links each row to GitHub and releases a held pull request with one key (issue #1440).

The owner had to leave the view, find the pull request and type a ``gh pr
edit`` command to let a held pull request go; now the row links to its page
and ``a`` asks before taking ``needs:human`` off.
"""

from __future__ import annotations

import asyncio
import io
import subprocess

from rich.console import Console
from textual.widgets import DataTable, Static

from dev_org.entries.tui import command, dialogs
from dev_org.entries.tui.keybar import KeyBar
from dev_org.entries.tui.needs_hold import what_cell
from dev_org.entries.tui.top import DevOrgTop
from dev_org.service.journal.follow import needs

REPO = "roykollensvendsen/dev-org"
HELD = {"number": 7, "title": "Show the link", "labels": [{"name": "needs:human"}], "createdAt": ""}


class FakeGitHub:
    """Stands in for the hub's GitHub access: records each command and answers as told."""

    def __init__(self, *, ok: bool = True) -> None:
        self.ok = ok
        self.commands: list[list[str]] = []

    def __call__(self, cmd: list[str], **how: object) -> subprocess.CompletedProcess[str]:
        assert set(how) == {"repo", "timeout"}
        self.commands.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0 if self.ok else 1, "", "")


def _drawn(text: object) -> str:
    out = io.StringIO()
    Console(file=out, force_terminal=True, color_system="truecolor", width=80).print(text)
    return out.getvalue()


def test_a_row_number_is_a_terminal_hyperlink_to_its_github_page() -> None:
    drawn = _drawn(what_cell("PR #7 Show the link", REPO))
    assert "\x1b]8;" in drawn
    assert f"https://github.com/{REPO}/pull/7" in drawn
    assert f"https://github.com/{REPO}/issues/12" in _drawn(what_cell("#12", REPO))
    assert "\x1b]8;" not in _drawn(what_cell("a decision", REPO))


def test_a_local_hub_has_no_page_to_link() -> None:
    assert needs.page_url("PR #7", "local:/tmp/x") is None


def _run(keys: list[str], fake: FakeGitHub) -> dict[str, object]:
    held = needs.reused(lambda: [dict(HELD)], seconds=3600)
    app = DevOrgTop(
        command.world_from({}, held=held()), refresh=lambda: command.live(lambda _: {}, held=held)
    )
    app.release_hold = command.releaser(held, run=fake)
    seen: dict[str, object] = {}

    async def go() -> None:
        async with app.run_test(size=(140, 40)) as pilot:
            app.action_go("needs")
            await pilot.pause()
            table = app.screen.query_one("#nd", DataTable)
            seen["link"] = _drawn(table.get_row_at(0)[2])
            seen["bar"] = app.screen.query_one(KeyBar).line().plain
            await pilot.press(keys[0])
            await pilot.pause()
            seen["asked"] = str(app.screen.query_one("#release-question", Static).content)
            for key in keys[1:]:
                await pilot.press(key)
            for _ in range(40):
                await pilot.pause(0.05)
                if fake.commands or keys[-1] != "y":
                    break
            app.reload()
            await pilot.pause()
            seen["rows"] = [what for _, what, _, _ in app.world.needs]

    asyncio.run(go())
    return seen


def test_y_releases_the_held_pull_request_and_its_row_leaves() -> None:
    fake = FakeGitHub()
    seen = _run(["a", "y"], fake)
    assert seen["asked"] == "Release #7 for dev-org to merge? y/n"
    assert "/pull/7" in str(seen["link"])
    assert " a approve " in str(seen["bar"])
    assert len(fake.commands) == 1
    assert fake.commands[0][1:4] == ["pr", "edit", "7"]
    assert fake.commands[0][-2:] == ["--remove-label", "needs:human"]
    assert seen["rows"] == []


def test_any_other_key_leaves_the_pull_request_held() -> None:
    fake = FakeGitHub()
    seen = _run(["a", "n"], fake)
    assert fake.commands == []
    assert seen["rows"] == ["PR #7 Show the link"]


def test_a_refused_release_keeps_the_row() -> None:
    fake = FakeGitHub(ok=False)
    held = needs.reused(lambda: [dict(HELD)], seconds=3600)
    held()
    assert command.releaser(held, run=fake)(7) is False
    assert held() == [HELD]


def test_approve_is_offered_only_on_a_held_pull_request_and_help_names_it() -> None:
    world = command.world_from({})
    world.needs = [("dev-org", "#12", "a decision waits", 3)]
    app = DevOrgTop(world)

    async def go() -> str:
        async with app.run_test(size=(140, 40)) as pilot:
            app.action_go("needs")
            await pilot.pause()
            return app.screen.query_one(KeyBar).line().plain

    assert " a approve " not in asyncio.run(go())
    assert any(key == "a" and "held pull request" in does for key, does in dialogs.HELP_KEYS)
