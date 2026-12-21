"""When a test that starts a real container can run at all.

A delivery's own checks run inside a sealed container that shows the
machine's programs, so ``podman`` is found there. It still cannot start a
container of its own: the box has no network and no user to map to.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

#: The file Podman puts in every container it starts.
CONTAINER_MARK = Path("/run/.containerenv")

needs_podman = pytest.mark.skipif(
    shutil.which("podman") is None or CONTAINER_MARK.exists(),
    reason="podman is not installed, or this is already inside a container",
)
