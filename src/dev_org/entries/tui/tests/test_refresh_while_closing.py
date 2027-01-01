"""A screen's one-second refresh stays quiet while the app closes.

On 18 December the key-speed test failed with "No screens on stack": the
refresh timer fired after the app had already taken its screens down.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from textual.app import App

from dev_org.entries.tui.widgets import Base

if TYPE_CHECKING:
    import pytest


def test_refresh_with_no_screen_on_the_stack_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    closing: App[None] = App()
    monkeypatch.setattr(Base, "app", property(lambda _screen: closing))
    assert closing.screen_stack == []
    Base().refresh_all()  # returns before it draws anything
