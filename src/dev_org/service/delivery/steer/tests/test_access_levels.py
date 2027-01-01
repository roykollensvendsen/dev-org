"""Which access level each role reaches, and that the old names still work (issue #2272)."""

from __future__ import annotations

import pytest

from dev_org.entries.api.mcp import registry
from dev_org.foundation.support import access_levels
from dev_org.foundation.support.access_levels import AccessLevel, role_access_level
from dev_org.service.delivery.steer import _can_steer


@pytest.mark.parametrize(
    ("role", "level"),
    [
        ("owner", AccessLevel.ADMIN),
        ("operator", AccessLevel.WORK),
        ("approver", AccessLevel.WORK),
        ("worker", AccessLevel.WORK),
        ("observer", AccessLevel.READ),
        ("no-such-role", AccessLevel.READ),
        ("", AccessLevel.READ),
    ],
)
def test_each_role_reaches_its_level(role: str, level: AccessLevel) -> None:
    assert role_access_level(role) is level


def test_the_mcp_registry_re_exports_the_same_names() -> None:
    assert registry.AccessLevel is access_levels.AccessLevel
    assert registry.role_access_level is access_levels.role_access_level


def test_steering_needs_work_access() -> None:
    assert _can_steer("owner")
    assert _can_steer("operator")
    assert not _can_steer("observer")
    assert not _can_steer("unknown")
