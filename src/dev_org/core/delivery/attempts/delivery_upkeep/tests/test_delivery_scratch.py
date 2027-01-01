"""The delivery's scratch-space checks live in a file of their own (issue #2169)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import dev_org.core.delivery.attempts.delivery_upkeep.scratch as delivery_package
from dev_org.core.delivery.attempts.delivery_upkeep.scratch import (
    clean_scratch,
    directory_usage,
    scratch_pause_reason,
    scratch_warning,
)

if TYPE_CHECKING:
    import pathlib

    import pytest


def test_the_scratch_checks_live_in_their_own_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The four checks come from the scratch module, which the doctor patches."""
    for function in (clean_scratch, directory_usage, scratch_pause_reason, scratch_warning):
        assert function.__module__ == "dev_org.core.delivery.attempts.delivery_upkeep.scratch"
        assert getattr(delivery_package, function.__name__) is function

    # the module's own name is the seam tests replace
    monkeypatch.setattr(delivery_package, "directory_usage", lambda _path: (100, 5))
    assert scratch_warning(tmp_path) == "work folder and /tmp are more than 80 % full"
    assert clean_scratch(tmp_path / "missing") == 0
