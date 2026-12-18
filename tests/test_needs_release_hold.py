"""Needs you links each row to GitHub and releases a held pull request with one key (issue #1440)."""

from __future__ import annotations

import asyncio
import io
import subprocess
from datetime import datetime

from rich.console import Console

from dev_org.follow import needs
from dev_org.tui.command import world_from
from dev_org.tui.dialogs import Help
from dev_org.tui.keybar import KeyBar
from dev_org.tui.needs_release import ReleaseDialog, linked
from dev_org.tui.top import DevOrgTop

REPO = "acme/dev-org"
NOW = datetime.fromisoformat("2026-12-18T10:00:00+00:00")
HELD = [
    {
        "number": 1438,
        "title": "Hold me",
        "labels": [{"name": "needs:human"}],
        "createdAt": "2026-12-18T09:00:00+00:00",
    }
]


def _drawn(text: object) -> str:
    out = io.StringIO()
    Console(file=out, force_terminal=True, color_system="truecolor", width=120).print(text)
    return out.getvalue()


def test_a_needs_row_links_its_number_to_github() -> None:
    drawn = _drawn(linked("PR #1438 Hold me", REPO))
    assert "\x1b]8;" in drawn
    assert "https://github.com/acme/dev-org/pull/1438" in drawn
    assert "https://github.com/acme/dev-org/issues/12" in _drawn(linked("#12 fix it", REPO))
    assert "\x1b]8;" not in _drawn(linked("payments: decide", REPO))


class FakeGitHub:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], *, repo: str, timeout: float) -> subprocess.CompletedProcess[str]:
        del repo, timeout
        self.calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, "", "")


def test_release_hold_removes_the_label_through_github() -> None:
    fake = FakeGitHub()
    assert needs.release_hold(1438, REPO, run=fake)
    assert fake.calls[0][1:] == ["pr", "edit", "1438", "-R", REPO, "--remove-label", "needs:human"]


def _run(keys: list[str]) -> tuple[list[int], list[str], DevOrgTop]:
    fake = FakeGitHub()
    released: list[int] = []
    shown: list[str] = []

    def release(number: int) -> bool:
        released.append(number)
        return needs.release_hold(number, REPO, run=fake)

    async def go() -> DevOrgTop:
        world = world_from({}, NOW, HELD)
        world.real = True
        top = DevOrgTop(world, repo=REPO, release=release)
        async with top.run_test(size=(140, 40)) as pilot:
            await pilot.press("3")
            await pilot.pause()
            shown.append(top.screen.query_one(KeyBar).line().plain)
            await pilot.press("a")
            await pilot.pause()
            assert isinstance(top.screen, ReleaseDialog)
            shown.append(str(top.screen.query_one("Static").render()))
            for key in keys:
                await pilot.press(key)
            await pilot.pause()
        return top

    top = asyncio.run(go())
    return released, shown, top


def test_y_releases_the_held_pull_request() -> None:
    released, shown, _ = _run(["y"])
    assert released == [1438]
    assert "Release #1438 for dev-org to merge? y/n" in shown[1]
    assert "a approve" in shown[0]


def test_any_other_key_leaves_it_held() -> None:
    released, _, _ = _run(["n"])
    assert released == []


def test_the_footer_hides_approve_when_no_held_pull_request_is_selected() -> None:
    async def go() -> str:
        world = world_from({}, NOW, HELD)
        world.real = True
        world.needs = [("dev-org", "#12 fix it", "waits on your answer", 5)]
        top = DevOrgTop(world, repo=REPO, release=bool)
        async with top.run_test(size=(140, 40)) as pilot:
            await pilot.press("3")
            await pilot.pause()
            return top.screen.query_one(KeyBar).line().plain

    assert "a approve" not in asyncio.run(go())


def test_a_released_hold_is_read_again_at_once() -> None:
    reads = []

    def read() -> list[dict[str, object]]:
        reads.append(1)
        return []

    cached = needs.reused(read, seconds=600)
    cached()
    cached()
    cached.forget()
    cached()
    assert len(reads) == 2


def test_help_describes_the_release_key() -> None:
    assert any("release a held pull request" in v for _, v in Help(real=True).rows())
