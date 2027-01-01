"""Execution environment over rootless Podman.

The rootless Podman backend for issue #7, implementing the
``ExecutionBackend`` contract from section 3.3: create, inspect, and end
isolated runs, with an explicit profile for workspace, mounts, network,
CPU, memory, processes, and runtime.

Isolation follows the specification: no general access to the home
directory, other tasks, administrative sockets, or control state; network
off by default; rootfs read-only; no-new-privileges. Rootless Podman
shares the host kernel and is not presented as strong isolation against a
kernel attack (section 10.5) — the pilot's threat model is agent actions,
not hostile kernels.
"""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: Keys a profile may set, and what each must be. Unknown keys are refused so
#: a typo cannot silently weaken isolation.
PROFILE_KEYS = {
    "workspace": str,
    "image": str,
    "network": bool,
    "cpu_limit": str,
    "memory_limit": str,
    "pids_limit": int,
    "read_only_rootfs": bool,
    "cap_drop_all": bool,
    "no_new_privileges": bool,
}


@dataclass
class RuntimeProfile:
    """An explicit, validated profile for one run (section 3.3)."""

    workspace: str
    image: str
    network: bool = False
    cpu_limit: str = "1"
    memory_limit: str = "512m"
    pids_limit: int = 128
    read_only_rootfs: bool = True
    cap_drop_all: bool = True
    no_new_privileges: bool = True
    extra: dict[str, object] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, profile: dict[str, object]) -> RuntimeProfile:
        """Build and validate a profile; an unknown key is a concrete refusal.

        A missing capability is a blockage, not a silent weakening (A21):
        if the profile asks for something this backend cannot enforce, the
        profile is rejected rather than run weaker.
        """
        unknown = set(profile) - set(PROFILE_KEYS)
        if unknown:
            msg = f"profile asks for keys this backend cannot enforce: {sorted(unknown)}"
            raise ValueError(msg)
        values: dict[str, object] = {}
        for key, kind in PROFILE_KEYS.items():
            if key in profile:
                value = profile[key]
                if not isinstance(value, kind):
                    msg = f"profile key {key} must be {kind.__name__}, got {type(value).__name__}"
                    raise TypeError(msg)
                values[key] = value
            elif key in ("workspace", "image"):
                msg = f"profile requires {key}"
                raise ValueError(msg)
        return cls(**values)  # type: ignore[arg-type]


def limit_args(rt: RuntimeProfile) -> list[str]:
    """The ``podman run`` arguments that enforce a profile's network, resource and privilege limits."""
    args = ["--network", "none" if not rt.network else "default"]
    args += ["--cpus", rt.cpu_limit, "--memory", rt.memory_limit, "--pids-limit", str(rt.pids_limit)]
    if rt.read_only_rootfs:
        args += ["--read-only"]
    if rt.cap_drop_all:
        args += ["--cap-drop", "ALL"]
    if rt.no_new_privileges:
        args += ["--security-opt", "no-new-privileges"]
    return args


class PodmanError(subprocess.CalledProcessError):
    """A podman command failed; the message includes podman's stderr.

    Still a ``CalledProcessError``, so a caller that catches that keeps
    working; only the message gains what podman said.
    """

    def __str__(self) -> str:
        """The command and exit status, followed by podman's stderr."""
        stderr = (self.stderr or "").strip()
        return f"{super().__str__()} podman said: {stderr or '(nothing on stderr)'}"


class PodmanBackend:
    """Create, inspect, and end rootless Podman containers."""

    def __init__(self, *, command: str = "podman") -> None:
        """Bind the backend to the podman command."""
        self.command = command

    def _run(self, args: list[str]) -> str:
        """Run a podman command and return its stdout, raising on failure.

        A failure raises ``PodmanError``, whose message carries podman's own
        stderr, so a CI log shows why podman failed and not only the command.
        """
        try:
            result = subprocess.run(  # noqa: S603
                [self.command, *args], capture_output=True, text=True, check=True
            )
        except subprocess.CalledProcessError as exc:
            raise PodmanError(exc.returncode, exc.cmd, exc.output, exc.stderr) from exc
        return result.stdout.strip()

    def pull(
        self,
        image: str,
        *,
        attempts: int = 3,
        wait: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Pull an image, retrying a failed pull up to ``attempts`` times.

        A registry that refuses one pull (a rate limit, a dropped
        connection) often accepts the next. A pull that still fails raises
        ``PodmanError`` naming the image and podman's stderr.
        """
        for attempt in range(1, attempts + 1):
            try:
                self._run(["pull", "--quiet", image])
            except PodmanError as exc:
                if attempt == attempts:
                    stderr = (exc.stderr or "").strip()
                    msg = f"could not pull {image} after {attempts} tries: {stderr}"
                    raise PodmanError(exc.returncode, exc.cmd, exc.output, msg) from exc
                sleep(wait)
            else:
                return

    def create(self, profile: dict[str, object]) -> str:
        """Create a container from a validated profile and return its ID."""
        rt = RuntimeProfile.from_mapping(profile)
        # podman cannot mount a volume whose host path does not exist; the
        # backend creates the workspace so a caller may pass a not-yet-created
        # directory (e.g. a pytest tmp_path that has not been written to).
        Path(rt.workspace).mkdir(parents=True, exist_ok=True)
        run_args: list[str] = ["run", "--detach", "--name", self._name(rt.workspace)]
        run_args += ["--volume", f"{rt.workspace}:/workspace:Z"]
        run_args += limit_args(rt)
        run_args += [rt.image, "sleep", "infinity"]
        return self._run(run_args)

    def inspect(self, runtime_id: str) -> dict[str, object]:
        """Report the container's state and resource use as JSON."""
        raw = self._run(["inspect", runtime_id, "--format", "{{json .State}}"])
        parsed: object = json.loads(raw)
        if not isinstance(parsed, dict):
            msg = f"expected a JSON object from podman inspect, got {type(parsed).__name__}"
            raise TypeError(msg)
        return parsed

    def exec_(self, runtime_id: str, command: list[str]) -> str:
        """Run a command inside the container and return its stdout.

        Used by the contract tests to probe the sandbox boundaries (A20).
        """
        return self._run(["exec", runtime_id, *command])

    def end(self, runtime_id: str) -> None:
        """Stop and remove the container, confirming it has stopped."""
        self._run(["stop", "--time", "5", runtime_id])
        self._run(["rm", "--force", runtime_id])

    def _name(self, workspace: str) -> str:
        """A unique, filesystem-safe container name for one run.

        The workspace name plus a short id, so a container left behind by a
        crashed previous run can never block a new one (podman run --name
        fails with 125 when the name is in use).
        """
        base = Path(workspace).name.replace("_", "-")
        return f"devorg-{base}-{uuid.uuid4().hex[:8]}"
