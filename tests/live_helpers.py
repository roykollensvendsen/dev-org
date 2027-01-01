"""Shared helpers for the live paid trial rentals (Hippius and Targon).

The two trial gates (test_live_trial.py, test_live_trial_targon.py) share
the ssh plumbing: dev-org's own ssh key, per-VM host-key pinning with
ssh-keyscan, the isolated ssh call, and the go/cap guard. Keeping them here
avoids duplicating the security-critical parts.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import os
import pathlib
import subprocess
import time
from typing import TYPE_CHECKING

from dev_org.adapters.machines.providers.attestation import ask_report_script

if TYPE_CHECKING:
    from collections.abc import Callable

#: The go and cap environment variables a trial needs.
GO = "DEV_ORG_TRIAL_ALLOWED"
CAP = "DEV_ORG_TRIAL_CAP_USD"
SSH_FOLDER = pathlib.Path.home() / ".config" / "dev-org" / "trial-ssh"
USER = "ubuntu"
KEY_NAME = "dev-org-trial"
POLL_EVERY_S = 5
READY_S = 5 * 60
#: ssh reads no config of this machine and forwards nothing (agent or display).
ISOLATED = (
    "-F",
    "/dev/null",
    "-o",
    "ForwardAgent=no",
    "-o",
    "ForwardX11=no",
    "-o",
    "ClearAllForwardings=yes",
)


class TrialError(RuntimeError):
    """The trial rental failed; the message never holds a token."""


def read_key(name: str, keys: pathlib.Path) -> str | None:
    """One ``NAME=value`` line from dev-org's own keys file."""
    try:
        for line in keys.read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def go_allowed() -> bool:
    """The explicit go and a cap must both be present."""
    allowed = os.environ.get(GO) == "1"
    try:
        cap = float(os.environ.get(CAP, "0"))
    except ValueError:
        cap = 0.0
    return allowed and cap > 0


def own_key() -> pathlib.Path:
    """dev-org's ssh key for the trials, made the first time, kept 0600."""
    SSH_FOLDER.mkdir(parents=True, exist_ok=True)
    SSH_FOLDER.chmod(0o700)
    private = SSH_FOLDER / "id_ed25519"
    if not private.exists():
        subprocess.run(  # ssh-keygen with our own arguments
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", KEY_NAME, "-f", str(private)],
            check=True,
            timeout=30,
        )
    private.chmod(0o600)
    return private


@dataclasses.dataclass(frozen=True)
class SshTarget:
    """One machine's ssh endpoint and its pinned host-key file."""

    key: pathlib.Path
    host_key_file: pathlib.Path
    ip: str
    port: int


def pin_host_key(*, target: SshTarget) -> bool:
    """Write the machine's host key into the per-VM known-hosts file.

    ``ssh-keyscan`` is used because it writes deterministically, unlike
    ssh's accept-new which can silently skip writing in some setups. The
    file lives in the per-VM ``hosts/`` folder and is dropped on teardown.
    """
    (SSH_FOLDER / "hosts").mkdir(parents=True, exist_ok=True)
    try:
        scanned = subprocess.run(  # ssh-keyscan with our own arguments
            ["ssh-keyscan", "-p", str(target.port), "-t", "ed25519,ecdsa,rsa", target.ip],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as error:
        message = f"ssh-keyscan failed for {target.ip}: {error}"
        raise TrialError(message) from None
    if scanned.returncode != 0 or not scanned.stdout.strip():
        return False
    target.host_key_file.write_bytes(scanned.stdout)
    target.host_key_file.chmod(0o600)
    return True


def ssh(
    target: SshTarget,
    remote: str,
    *,
    data: bytes = b"",
    timeout_s: int = 60,
) -> subprocess.CompletedProcess[bytes]:
    """An isolated ssh call: no config, no forwarding, host key held strictly.

    The host key was pinned into the per-VM known-hosts file by
    ``pin_host_key`` first; every call holds it strictly (``yes``).
    """
    argv = [
        "ssh",
        *ISOLATED,
        "-i",
        str(target.key),
        "-p",
        str(target.port),
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={target.host_key_file}",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ServerAliveInterval=20",
        f"{USER}@{target.ip}",
        remote,
    ]
    try:
        return subprocess.run(  # ssh with our own arguments
            argv, input=data, capture_output=True, timeout=timeout_s + 30, check=False
        )
    except subprocess.TimeoutExpired as error:
        message = f"ssh to {target.ip} did not answer in {timeout_s} s"
        raise TrialError(message) from error


def wait_ssh_ready(
    *,
    get_state: Callable[[str], dict[str, object]],
    vm_id: str,
    key: pathlib.Path,
    host_key_file: pathlib.Path,
) -> SshTarget:
    """Wait until the VM runs, answers on ssh, and its host key is pinned.

    ``get_state`` returns the provider's state dict for ``vm_id``. ``running``
    alone is not enough: sshd may still be starting. Poll the first ssh
    (after pinning the host key) until it answers, within the ready window.
    Returns the target.
    """
    deadline = time.monotonic() + READY_S
    last_state = ""
    while time.monotonic() < deadline:
        state = get_state(vm_id)
        status = str(state.get("status", "")).lower()
        ip = state.get("public_ip")
        if status == "running" and ip:
            target = SshTarget(
                key=key,
                host_key_file=host_key_file,
                ip=str(ip),
                port=int(str(state.get("ssh_port") or 22)),
            )
            try:
                if pin_host_key(target=target):
                    done = ssh(target, "true", timeout_s=30)
                    if done.returncode == 0:
                        return target
                    last_state = done.stderr.decode(errors="replace").strip()[-200:]
                else:
                    last_state = "host key not offered yet"
            except TrialError:
                last_state = "ssh not answering yet"
        time.sleep(POLL_EVERY_S)
    message = f"VM {vm_id} did not answer on ssh in {READY_S // 60} minutes: {last_state}"
    raise TrialError(message)


def drop_host_key(*, host_key_file: pathlib.Path) -> None:
    """Remove the per-VM known-hosts file; the key belongs to that VM alone."""
    with contextlib.suppress(OSError):
        host_key_file.unlink()


def ask_report(target: SshTarget) -> tuple[str, bytes, bytes, bytes]:
    """Ask the guest for a fresh report; (provider, raw, aux, nonce).

    ``provider`` is the configfs-tsm provider name ("sev_guest" for AMD,
    "tdx_guest" for Intel); the caller picks the matching verifier. A
    machine that gives no report is refused.
    """
    nonce = os.urandom(64)
    script = ask_report_script(nonce)
    done = ssh(target, "bash -s", data=script.encode(), timeout_s=60)
    said: dict[str, str] = {}
    for line in done.stdout.decode(errors="replace").splitlines():
        if " " in line:
            k, _, v = line.partition(" ")
            said[k] = v
    if done.returncode != 0 or not said.get("report"):
        out = done.stdout.decode(errors="replace").strip()[-300:]
        err = done.stderr.decode(errors="replace").strip()[-300:]
        message = f"the machine gave no report (code {done.returncode}): out={out!r} err={err!r}"
        raise TrialError(message)
    provider = base64.b64decode(said.get("provider", "")).decode(errors="replace").strip() or "sev_guest"
    raw = base64.b64decode(said["report"])
    aux = base64.b64decode(said.get("table", ""))
    return provider, raw, aux, nonce
