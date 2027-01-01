r"""Live paid trial rental on Targon: create, attest, run, teardown.

Targon's contract differs from Hippius's: a VM is registered with
``POST /orgs/<org>/workloads`` (``type: VM``, ``resource_name``, registered
``ssh_keys``), started with ``POST .../deploy``, and has no provider-side
lifetime — its lifetime is dev-org's to keep, and teardown is ours.

The flow mirrors the Hippius trial: cap and go first, register our ssh
key, create the VM, deploy, wait until ssh answers and pin its host key,
attest (fresh SNP report via configfs-tsm, verified against AMD's chain),
run ``uname -a``, and always tear down in a ``finally``.

The chosen resource is a confidential-compute VM; when it is an AMD
SEV-SNP CPU the AMD attestation proves it. This gate is the live proof of
Targon's API contract end to end.

Run only with your go and a cap:

    DEV_ORG_TRIAL_ALLOWED=1 DEV_ORG_TRIAL_CAP_USD=2 \\
      uv run python -m pytest src/dev_org/adapters/machines/providers/tests/test_live_trial_targon.py -m live
      -q -s
"""

from __future__ import annotations

import json
import pathlib
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest
from live_helpers import (
    CAP,
    GO,
    KEY_NAME,
    SSH_FOLDER,
    TrialError,
    ask_report,
    drop_host_key,
    go_allowed,
    own_key,
    read_key,
    ssh,
    wait_ssh_ready,
)

from dev_org.adapters.machines.providers.attestation import fetch, verify

KEYS = pathlib.Path.home() / ".config" / "dev-org" / "keys.env"
TARGON_API = "https://api.targon.com/tha/v3"
IMAGE = "ubuntu-24-04-lts"
#: The confidential-compute VM type to rent (an AMD SEV-SNP CPU VM when free).
RESOURCE = "h100-small"
USER = "ubuntu"


pytestmark = [
    pytest.mark.real_home,  # the keys file is found in the real home at import
    pytest.mark.real_engine,  # calls a provider, so the network guard lets it out (issue #6017)
    pytest.mark.skipif(
        not go_allowed(),
        reason=f"paid trial rental needs {GO}=1 and {CAP}>0",
    ),
]


class TargonClient:
    """The few Targon calls the trial makes; the key only in the header."""

    def __init__(self, token: str) -> None:
        """Bind the client to the dev-org Targon key."""
        self.token = token
        self._org: str | None = None

    def _call(
        self, method: str, path: str, body: dict[str, object] | None = None
    ) -> dict[str, object] | list[object]:
        """One call to the Targon API; the key never leaves the header."""
        data = None if body is None else json.dumps(body).encode()
        request = Request(  # noqa: S310 - TARGON_API is a fixed https constant
            TARGON_API + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=30) as answer:  # noqa: S310 - request is https
                raw = answer.read()
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            message = f"Targon {method} {path}: {error}"
            raise TrialError(message) from None
        if not raw.strip():
            return {}
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, (dict, list)) else {}

    @property
    def org(self) -> str:
        """The organisation's slug: the personal one the key belongs to."""
        if self._org is None:
            answer = self._call("GET", "/orgs")
            raw_items = answer.get("items") if isinstance(answer, dict) else None
            items = raw_items if isinstance(raw_items, list) else []
            personal = [o for o in items if isinstance(o, dict) and o.get("org_type") == "PERSONAL"] or items
            if not personal:
                message = "Targon answered with no organisation for the key"
                raise TrialError(message)
            slug = personal[0].get("slug")
            assert isinstance(slug, str)
            self._org = slug
        return self._org

    def ssh_key_uid(self, *, public: str) -> str:
        """The uid of our key on the account, saved the first time."""
        answer = self._call("GET", f"/orgs/{self.org}/ssh-keys?limit=100")
        raw_items = answer.get("items") if isinstance(answer, dict) else None
        items = raw_items if isinstance(raw_items, list) else []
        for key in items:
            if isinstance(key, dict) and str(key.get("public_key_raw", "")).split()[:2] == public.split()[:2]:
                uid = key.get("uid")
                assert isinstance(uid, str)
                return uid
        answer = self._call("POST", f"/orgs/{self.org}/ssh-keys", {"name": KEY_NAME, "ssh_key": public})
        assert isinstance(answer, dict)
        uid = answer.get("uid")
        assert isinstance(uid, str)
        return uid

    def create_vm(self, *, name: str, ssh_key_uid: str) -> str:
        """Register a VM of ``RESOURCE`` reached with our key; returns its uid."""
        body: dict[str, object] = {
            "type": "VM",
            "name": name,
            "image": IMAGE,
            "resource_name": RESOURCE,
            "ssh_keys": [ssh_key_uid],
            "vm_config": {"hostname": name},
        }
        answer = self._call("POST", f"/orgs/{self.org}/workloads", body)
        assert isinstance(answer, dict)
        uid = answer.get("uid")
        if not isinstance(uid, str):
            message = f"Targon answered without a uid for {name}"
            raise TrialError(message)
        return uid

    def deploy(self, uid: str) -> None:
        """Start the VM; from here it costs."""
        self._call("POST", f"/orgs/{self.org}/workloads/{uid}/deploy", {})

    def state(self, uid: str) -> dict[str, object]:
        """The workload's state, with ``status`` at the top."""
        answer = self._call("GET", f"/orgs/{self.org}/workloads/{uid}/state")
        assert isinstance(answer, dict)
        return answer

    def delete(self, uid: str) -> None:
        """Delete the VM; a 404 (already gone) counts as done."""
        try:
            self._call("DELETE", f"/orgs/{self.org}/workloads/{uid}")
        except TrialError as error:
            if "404" in str(error):
                return
            raise


def run_trial() -> dict[str, object]:
    """Create, attest, run and tear down one Targon VM; always tears down."""
    token = read_key("TARGON_API_KEY", KEYS)
    if not token:
        message = "TARGON_API_KEY missing from ~/.config/dev-org/keys.env"
        raise TrialError(message)
    targon = TargonClient(token)
    key = own_key()
    public = key.with_suffix(".pub").read_text().split()
    ssh_key_uid = targon.ssh_key_uid(public=" ".join(public[:2]))

    uid = None
    started = False
    try:
        uid = targon.create_vm(name=f"devorg-trial-{int(time.time())}", ssh_key_uid=ssh_key_uid)
        targon.deploy(uid)
        started = True
        host_key_file = SSH_FOLDER / "hosts" / uid
        target = wait_ssh_ready(get_state=targon.state, vm_id=uid, key=key, host_key_file=host_key_file)

        # The host key is now pinned; ask for a fresh report and verify it.
        provider, raw, aux, nonce = ask_report(target)
        family = "intel-tdx" if provider == "tdx_guest" else "amd-snp"
        attested = verify(family, evidence=raw, expected=nonce, aux=aux, options={"get": fetch})

        # Only an attested machine is used; the command is harmless.
        done = ssh(target, "uname -a", timeout_s=60)
        if done.returncode != 0:
            message = f"uname failed: {done.stderr.decode(errors='replace').strip()[-200:]}"
            raise TrialError(message)
        return {
            "uid": uid,
            "family": str(attested.get("family") or family),
            "level": str(attested.get("level") or ""),
            "product": str(attested.get("product") or ""),
            "measurement": str(attested.get("measurement") or attested.get("mr_td") or ""),
            "uname": done.stdout.decode(errors="replace").strip(),
        }
    finally:
        # RULE: a rented machine is torn down whatever happened.
        if uid is not None:
            try:
                targon.delete(uid)
            except TrialError as error:
                if started:
                    print(f"trial: delete failed ({error}); reaper must clean up")  # noqa: T201
            drop_host_key(host_key_file=SSH_FOLDER / "hosts" / uid)


@pytest.mark.live
def test_a_paid_trial_rental_on_targon_attests_runs_and_tears_down() -> None:
    """One real Targon VM is attested, used once, and always torn down."""
    result = run_trial()
    assert str(result["family"]) in {"amd-snp", "intel-tdx"}
    assert str(result["level"])  # the verification level is reported honestly
    assert str(result["uname"]).startswith("Linux")
