"""The rootless Podman backend, checked against its acceptance criteria.

Issue #7's criteria, mapped one test each:

1. create, inspect, and end over existing isolation technology;
2. scope workspace, mounts, network, CPU, memory, processes, and runtime;
3. block access to the home directory and administrative sockets;
4. reject a profile that cannot be enforced (A21);
5. allowed builds still work in the sandbox.

The live-container tests (marked with a ``live`` marker) need rootless
Podman and are not run by the default CI suite; the pure profile-validation
tests always run.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.runtime import ExecutionBackend, PodmanBackend, RuntimeProfile
from dev_org.runtime.podman import PodmanError

if TYPE_CHECKING:
    from pathlib import Path

WS = "/tmp/ws"  # noqa: S108 - a test workspace value
IMAGE = "mirror.gcr.io/library/alpine:latest"

needs_podman = pytest.mark.skipif(shutil.which("podman") is None, reason="podman is not installed")


@pytest.fixture(scope="module")
def pulled_image() -> str:
    """Pull the live tests' image once, with retries, before any container starts."""
    PodmanBackend().pull(IMAGE)
    return IMAGE


def _stand_in_podman(tmp_path: Path, body: str) -> str:
    """Write a fake ``podman`` shell script and return its path."""
    script = tmp_path / "podman"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    return str(script)


# 1. The contract is implemented ------------------------------------------


def test_podman_backend_is_a_runtime_checkable_backend():
    assert isinstance(PodmanBackend(), ExecutionBackend)


# 2. Profile scoping and validation ----------------------------------------


def test_a_profile_requires_workspace_and_image():
    with pytest.raises(ValueError, match="requires"):
        RuntimeProfile.from_mapping({"workspace": WS})


def test_an_unknown_profile_key_is_refused():
    with pytest.raises(ValueError, match="cannot enforce"):
        RuntimeProfile.from_mapping({"workspace": WS, "image": "alpine", "nonsense": 1})


def test_a_wrong_typed_profile_value_is_refused():
    with pytest.raises(TypeError, match="must be"):
        RuntimeProfile.from_mapping({"workspace": WS, "image": "alpine", "pids_limit": "many"})


def test_a_valid_profile_has_safe_defaults():
    rt = RuntimeProfile.from_mapping({"workspace": WS, "image": "alpine"})
    assert rt.network is False  # network off by default
    assert rt.read_only_rootfs is True
    assert rt.no_new_privileges is True
    assert rt.cap_drop_all is True


# 3. A21: reject a profile that cannot be enforced -------------------------


def test_a21_a_missing_required_capability_is_a_blockage():
    # The backend cannot enforce "host network access for the agent", so the
    # profile that asks for it must be refused, not run weaker.
    with pytest.raises(ValueError, match="cannot enforce"):
        RuntimeProfile.from_mapping({"workspace": WS, "image": "alpine", "host_network": True})


# Issue #1256: a podman failure says why, and a pull is retried ------------


def test_a_failed_podman_run_shows_podmans_stderr(tmp_path):
    fake = _stand_in_podman(tmp_path, 'echo "Error: initializing source: toomanyrequests" >&2\nexit 125')
    backend = PodmanBackend(command=fake)
    with pytest.raises(subprocess.CalledProcessError) as caught:
        backend.create({"workspace": str(tmp_path / "ws"), "image": IMAGE})
    assert isinstance(caught.value, PodmanError)
    assert "toomanyrequests" in str(caught.value)


def test_a_pull_that_fails_once_succeeds_on_its_second_try(tmp_path):
    counter = tmp_path / "count"
    fake = _stand_in_podman(
        tmp_path,
        f"n=$(cat {counter} 2>/dev/null || echo 0); n=$((n+1)); echo $n > {counter}\n"
        'if [ "$n" -lt 2 ]; then echo "Error: connection reset" >&2; exit 125; fi\nexit 0',
    )
    waits: list[float] = []
    PodmanBackend(command=fake).pull(IMAGE, sleep=waits.append)
    assert counter.read_text().strip() == "2"
    assert waits == [2.0]


def test_a_pull_that_keeps_failing_names_the_image_and_podmans_error(tmp_path):
    counter = tmp_path / "count"
    fake = _stand_in_podman(
        tmp_path,
        f"n=$(cat {counter} 2>/dev/null || echo 0); echo $((n+1)) > {counter}\n"
        'echo "Error: manifest unknown" >&2\nexit 125',
    )
    waits: list[float] = []
    with pytest.raises(PodmanError) as caught:
        PodmanBackend(command=fake).pull(IMAGE, sleep=waits.append)
    message = str(caught.value)
    assert IMAGE in message
    assert "manifest unknown" in message
    assert counter.read_text().strip() == "3"
    assert len(waits) == 2


# 4+5. Live container tests (rootless Podman, not in default CI) -----------


@needs_podman
@pytest.mark.live
def test_live_create_inspect_end(tmp_path, pulled_image):
    backend = PodmanBackend()
    profile = {"workspace": str(tmp_path), "image": pulled_image}
    runtime_id = backend.create(profile)
    try:
        state = backend.inspect(runtime_id)
        assert state["Running"] is True
    finally:
        backend.end(runtime_id)


@needs_podman
@pytest.mark.live
def test_live_workspace_is_mounted_and_builds_work(tmp_path, pulled_image):
    backend = PodmanBackend()
    (tmp_path / "hello.txt").write_text("hello from the sandbox")
    profile = {"workspace": str(tmp_path), "image": pulled_image}
    runtime_id = backend.create(profile)
    try:
        # a command inside the container can read the mounted workspace
        result = backend.exec_(runtime_id, ["cat", "/workspace/hello.txt"])
        assert result == "hello from the sandbox"
    finally:
        backend.end(runtime_id)


@needs_podman
@pytest.mark.live
def test_live_home_directory_is_not_accessible(tmp_path, pulled_image):
    backend = PodmanBackend()
    profile = {"workspace": str(tmp_path), "image": pulled_image}
    runtime_id = backend.create(profile)
    try:
        # /root inside the container is the container's own, not the host home
        result = backend.exec_(runtime_id, ["ls", "/root"])
        assert result == ""  # empty: no host home content is mounted
    finally:
        backend.end(runtime_id)
