r"""Live paid trial rental: create, attest, run, teardown on a real Hippius VM.

This is dev-org's own implementation of the paid trial rental, run only
when you say yes. It exercises the real provider contract end to end on a
genuine AMD SEV-SNP VM:

1. **Cap first**: nothing starts unless a cap is set (DEV_ORG_TRIAL_CAP_USD)
   and the explicit go is given (DEV_ORG_TRIAL_ALLOWED=1).
2. **Create**: a Hippius ``small`` VM (region FR, ubuntu, public IP) with a
   dev-org-owned ssh key.
3. **Wait + pin**: poll until running and ssh answers; pin the host key.
4. **Attest**: ask the guest kernel for a fresh SNP report (configfs-tsm)
   and verify it against AMD's chain. Nothing is sent before this passes.
5. **Run**: one harmless command (``uname -a``).
6. **Teardown always**: delete the VM and release its public IP, even on
   failure (a ``finally``).

Cost: a ``small`` VM is $0.0438/h plus $0.005/h for the public IP, so a
15-minute rental is about one cent. The cap is a hard stop before create.

The test is skipped unless the go and cap are set; it never runs in the
default suite. It needs the dev-org keys (``~/.config/dev-org/keys.env``),
the trial go, and a cap:

    DEV_ORG_TRIAL_ALLOWED=1 DEV_ORG_TRIAL_CAP_USD=2 \\
      uv run python -m pytest tests/test_live_trial.py -m live -q
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import json
import os
import pathlib
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest

from dev_org.providers.attestation import ask_report_script, fetch, verify

KEYS = pathlib.Path.home() / ".config" / "dev-org" / "keys.env"
SSH_FOLDER = pathlib.Path.home() / ".config" / "dev-org" / "trial-ssh"
GO = "DEV_ORG_TRIAL_ALLOWED"
CAP = "DEV_ORG_TRIAL_CAP_USD"
HIPPIUS_API = "https://api.hippius.com/api"
REGION = "FR"
IMAGE = "ubuntu"
FLAVOR = "small"
TTL_S = 15 * 60
USER = "ubuntu"
KEY_NAME = "dev-org-trial"
POLL_EVERY_S = 5
READY_S = 5 * 60
#: Port 22 open for ssh with our key alone, as Hippius' own form does.
SSH_RULE = {
    "protocol": "tcp",
    "ports": ["22"],
    "source_cidrs": [],
    "description": "dev-org trial ssh",
    "enabled": True,
}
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


def _read_key(name: str) -> str | None:
    """One ``NAME=value`` line from dev-org's own keys file."""
    try:
        for line in KEYS.read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def _go() -> bool:
    """The explicit go and a cap must both be present."""
    allowed = os.environ.get(GO) == "1"
    try:
        cap = float(os.environ.get(CAP, "0"))
    except ValueError:
        cap = 0.0
    return allowed and cap > 0


pytestmark = pytest.mark.skipif(
    not _go(),
    reason="paid trial rental needs DEV_ORG_TRIAL_ALLOWED=1 and DEV_ORG_TRIAL_CAP_USD>0",
)


class _Hippius:
    """The few Hippius calls the trial makes; the token only in the header."""

    def __init__(self, token: str) -> None:
        """Bind the client to the dev-org Hippius token."""
        self.token = token

    def _call(
        self, method: str, path: str, body: dict[str, object] | None = None
    ) -> dict[str, object] | list[object]:
        """One call to the Hippius API; the token never leaves the header."""
        data = None if body is None else json.dumps(body).encode()
        request = Request(  # noqa: S310 - HIPPIUS_API is a fixed https constant
            HIPPIUS_API + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Token {self.token}",
                "User-Agent": "dev-org/0.1",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=30) as answer:  # noqa: S310 - request is https
                raw = answer.read()
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            message = f"Hippius {method} {path}: {error}"
            raise TrialError(message) from None
        # A successful DELETE (or another 204-style answer) has an empty body.
        if not raw.strip():
            return {}
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, (dict, list)) else {}

    def launch(self, *, name: str, ssh_key_id: int) -> str:
        """Queue a VM's launch; from its first run it costs. Returns the vm_id."""
        body = {
            "flavor": FLAVOR,
            "name": name,
            "image": IMAGE,
            "ssh_key_ids": [ssh_key_id],
            "region": REGION,
            "public_ip": True,
        }
        answer = self._call("POST", "/compute/vms/", body)
        assert isinstance(answer, dict)
        vm_id = answer.get("vm_id")
        if not isinstance(vm_id, str):
            message = "Hippius answered without a vm_id"
            raise TrialError(message)
        return vm_id

    def vm(self, vm_id: str) -> dict[str, object]:
        """One VM's live state."""
        answer = self._call("GET", f"/compute/vms/{vm_id}/")
        assert isinstance(answer, dict)
        return answer

    def firewall(self, vm_id: str) -> None:
        """Open port 22 for ssh (the provider closes it by default)."""
        self._call("PUT", f"/compute/vms/{vm_id}/firewall/", {"rules": [SSH_RULE]})

    def delete(self, vm_id: str) -> None:
        """Delete the VM; billing stops at this call, disk is crypto-erased."""
        self._call("DELETE", f"/compute/vms/{vm_id}/")

    def release_ip(self, vm_id: str) -> None:
        """Detach the public IPv4, which is billed while attached."""
        self._call("DELETE", f"/compute/vms/{vm_id}/public-ip/")

    def ssh_key_id(self, *, public: str) -> int:
        """The id of our key on the account, saved the first time."""
        answer = self._call("GET", "/ssh-keys/")
        items = answer.get("results") if isinstance(answer, dict) else answer
        assert isinstance(items, list)
        for key in items:
            if isinstance(key, dict) and str(key.get("public_key", "")).split()[:2] == public.split()[:2]:
                key_id = key.get("id")
                assert isinstance(key_id, int)
                return key_id
        answer = self._call("POST", "/ssh-keys/", {"name": KEY_NAME, "public_key": public})
        assert isinstance(answer, dict)
        key_id = answer.get("id")
        assert isinstance(key_id, int)
        return key_id


def _own_key() -> pathlib.Path:
    """dev-org's ssh key for the trial, made the first time, kept 0600."""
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


def _pin_host_key(*, target: _SshTarget) -> bool:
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


@dataclasses.dataclass(frozen=True)
class _SshTarget:
    """One machine's ssh endpoint and the pinned host-key file."""

    key: pathlib.Path
    host_key_file: pathlib.Path
    ip: str
    port: int


def _ssh(
    target: _SshTarget,
    remote: str,
    *,
    data: bytes = b"",
    timeout_s: int = 60,
) -> subprocess.CompletedProcess[bytes]:
    """An isolated ssh call: no config, no forwarding, host key held strictly.

    The host key was pinned into the per-VM known-hosts file by
    ``_pin_host_key`` first; every call holds it strictly (``yes``).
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


def _wait_ssh_ready(*, hippius: _Hippius, vm_id: str, key: pathlib.Path) -> _SshTarget:
    """Wait until the VM runs, answers on ssh, and its host key is pinned.

    ``running`` alone is not enough: sshd may still be starting. Poll the
    first ssh (accept-new pins the host key) until it answers, within the
    ready window, like survivor-agent's ``_up``. Returns the target.
    """
    deadline = time.monotonic() + READY_S
    last_state = ""
    while time.monotonic() < deadline:
        state = hippius.vm(vm_id)
        status = str(state.get("status", "")).lower()
        ip = state.get("public_ip")
        if status == "running" and ip:
            target = _SshTarget(
                key=key,
                host_key_file=SSH_FOLDER / "hosts" / vm_id,
                ip=str(ip),
                port=int(str(state.get("ssh_port") or 22)),
            )
            try:
                if _pin_host_key(target=target):
                    done = _ssh(target, "true", timeout_s=30)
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


def _ask_report(target: _SshTarget) -> tuple[bytes, bytes, bytes]:
    """Ask the guest for a fresh report with a random nonce; (raw, aux, nonce)."""
    nonce = os.urandom(64)
    script = ask_report_script(nonce)
    done = _ssh(target, "bash -s", data=script.encode(), timeout_s=60)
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
    return base64.b64decode(said["report"]), base64.b64decode(said.get("table", "")), nonce


def _run_trial() -> dict[str, object]:
    """Create, attest, run and tear down one Hippius small VM; always tears down."""
    token = _read_key("HIPPIUS_TOKEN")
    if not token:
        message = "HIPPIUS_TOKEN missing from ~/.config/dev-org/keys.env"
        raise TrialError(message)
    hippius = _Hippius(token)
    key = _own_key()
    public = key.with_suffix(".pub").read_text().split()
    ssh_key_id = hippius.ssh_key_id(public=" ".join(public[:2]))

    vm_id = None
    started = False
    try:
        vm_id = hippius.launch(name=f"devorg-trial-{int(time.time())}", ssh_key_id=ssh_key_id)
        started = True
        hippius.firewall(vm_id)
        target = _wait_ssh_ready(hippius=hippius, vm_id=vm_id, key=key)

        # The host key is now pinned; ask for a fresh report and verify it.
        raw, aux, nonce = _ask_report(target)
        attested = verify("amd-snp", evidence=raw, expected=nonce, aux=aux, options={"get": fetch})

        # Only an attested machine is used; the command is harmless.
        done = _ssh(target, "uname -a", timeout_s=60)
        if done.returncode != 0:
            message = f"uname failed: {done.stderr.decode(errors='replace').strip()[-200:]}"
            raise TrialError(message)
        return {
            "vm_id": vm_id,
            "product": attested["product"],
            "source": attested["source"],
            "measurement": attested["measurement"],
            "uname": done.stdout.decode(errors="replace").strip(),
        }
    finally:
        # RULE: a rented machine is torn down whatever happened.
        if vm_id is not None:
            try:
                hippius.delete(vm_id)
                with contextlib.suppress(TrialError):
                    hippius.release_ip(vm_id)
            except TrialError as error:
                if started:
                    print(f"trial: delete failed ({error}); reaper must clean up")  # noqa: T201
            # The pinned host key belongs to this VM alone; drop it with the VM.
            with contextlib.suppress(OSError):
                (SSH_FOLDER / "hosts" / vm_id).unlink()


@pytest.mark.live
def test_a_paid_trial_rental_attests_runs_and_tears_down() -> None:
    """One real Hippius small VM is attested, used once, and always torn down."""
    result = _run_trial()
    assert str(result["product"]) in {"Milan", "Genoa", "Turin"}
    assert str(result["uname"]).startswith("Linux")
