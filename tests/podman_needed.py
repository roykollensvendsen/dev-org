"""The one rule for when a test that starts a real Podman container can run."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

#: Podman writes this file in every container it starts.
CONTAINER_MARK = Path("/run/.containerenv")


def podman_missing(mark: Path = CONTAINER_MARK) -> str:
    """Why no container can start here, or an empty string when one can.

    A delivery's checks already run in a rootless container that maps one user
    only. Podman is installed there, but cannot start a container of its own.
    """
    if shutil.which("podman") is None:
        return "podman is not installed"
    if mark.exists():
        return "already inside a container, where podman cannot start another"
    return ""


needs_podman = pytest.mark.skipif(bool(podman_missing()), reason=podman_missing() or "podman can run")
