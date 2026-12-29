"""Fail the test whose tmux call named no socket of its own (TMUX-R27, issue #5764).

The audit hook of ``_tmux_guard`` refuses such a call as it starts, but the
code under test may catch the error and carry on, and the test would pass.
This check fails the test afterwards, naming it and every refused command.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import _tmux_guard
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def every_tmux_call_names_its_socket(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail a test that started a tmux call without ``-S``."""
    yield
    refused = _tmux_guard.take_refusals(request.node.nodeid)
    if refused:
        pytest.fail(
            f"{request.node.nodeid} ran tmux without a socket of its own: {'; '.join(refused)}. "
            "Name a socket under tmp_path with -S in every tmux call (TMUX-R27)"
        )
