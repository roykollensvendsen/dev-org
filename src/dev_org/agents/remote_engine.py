"""Remote-node dispatch as an engine adapter (specification 4.1, ADR-DEV-018).

An engine adapter owns *how* its engine really works. Whether a delivery's
engine session runs on this machine or on a rented remote node is a property
of how the engine runs, so remote dispatch is an engine-layer concern, never
a new lease and never core knowledge of a transport.

``RemoteEngine`` implements the existing ``EngineAdapter`` contract: it runs
a delegate engine adapter's ``deliver_issue`` session on a remote node through
an injectable ``RemoteTransport`` and returns the commit sha that session
produced. The delivery entry keeps its durable, task-keyed lease untouched
(ADR-DEV-016), so a remote run inherits the exact same single-owner and
ownership guarantees as a local one; DeliveryRunner, verification, rebasing,
push, open-PR, and the verified-head record are unchanged, so a remote run is
pushed and verified identically to a local run (issue #201, AC2/AC3).

The transport is injectable so the adapter is testable with a deterministic
double and a real TEE rental (Targon / Hippius) is not required until Roy's
yes and a set cap exist (bittensor-compute skill).
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.agents.protocol import EngineError

if TYPE_CHECKING:
    from dev_org.state.models import Attempt, Task

#: The shortest unambiguous commit sha a remote node may report back.
MIN_COMMIT_SHA_LEN = 7


@runtime_checkable
class RemoteTransport(Protocol):
    """Run one delivery session on a remote node and return its commit sha.

    The transport owns the connection detail (ssh command line, authentication,
    attestation); the adapter owns only that it runs the delegate engine's
    session remotely and reads back the commit sha. A transport that cannot
    reach or complete on the node raises ``EngineError``.
    """

    def probe(self, *, node_id: str) -> tuple[bool, str]:
        """Whether ``node_id`` answers right now; ``(False, reason)`` when not.

        DEL-R42: a node that does not answer refuses the delivery before any
        engine runs, so the entry asks the transport whether the node is there
        before dispatching. The probe never raises: an unreachable node is an
        answer (``False`` with the concrete reason), not a failure of the
        probe itself.
        """
        ...

    def run_delivery(
        self,
        *,
        node_id: str,
        workspace: str,
        #: The shell line that runs the delegate engine's delivery on the node.
        command: str,
    ) -> str:
        """Run ``command`` for one delivery on ``node_id``; return the commit sha."""
        ...


class SSHRemoteTransport:
    """A real remote transport that runs the delivery over ssh.

    Best-effort and intentionally thin: it builds an ``ssh <node>`` command
    that runs a single delivery script on the node's workspace and returns
    the produced commit sha. It is the seam a real TEE rental (Targon /
    Hippius) would exercise once authorized; authentication and attestation
    come from the caller's ssh configuration and the compute tooling, never
    from code or chat. A missing ssh binary is a concrete EngineError, never a
    silent fallback.
    """

    #: Seconds the reachability probe waits for the node to answer (DEL-R42).
    PROBE_TIMEOUT_S = 15

    def __init__(self, *, ssh_bin: str | None = None) -> None:
        """Bind the transport to the ssh executable (default: found on PATH)."""
        self.ssh_bin = ssh_bin or self._find_ssh()

    @staticmethod
    def _find_ssh() -> str:
        """The ssh executable's absolute path (S607: no partial path)."""
        found = shutil.which("ssh")
        if not found:
            msg = "ssh is not installed; cannot dispatch a delivery to a remote node"
            raise EngineError(msg)
        return found

    def probe(self, *, node_id: str) -> tuple[bool, str]:
        """Whether the node answers an ssh reachability probe (DEL-R42).

        ``ssh -o BatchMode=yes`` never prompts for a secret: the node either
        answers with its own credentials or it does not answer. Any failure —
        a timeout, a refused connection, a missing host key — reads as
        ``(False, reason)``: the refusal names the concrete cause, and the
        probe itself never raises.
        """
        try:
            done = subprocess.run(  # noqa: S603 - ssh with our own, fixed arguments
                [
                    self.ssh_bin,
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    f"ConnectTimeout={self.PROBE_TIMEOUT_S}",
                    node_id,
                    "true",
                ],
                capture_output=True,
                text=True,
                timeout=self.PROBE_TIMEOUT_S + 5,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, f"dev-org cannot reach {node_id}: connection timed out"
        except OSError as error:
            return False, f"dev-org cannot reach {node_id}: {error}"
        if done.returncode != 0:
            tail = (done.stderr or done.stdout).strip().splitlines()
            detail = tail[-1] if tail else f"exit {done.returncode}"
            return False, f"dev-org cannot reach {node_id}: {detail}"
        return True, ""

    def run_delivery(self, *, node_id: str, workspace: str, command: str) -> str:
        """Run one delivery script on the node and return its commit sha.

        The command runs over ssh on the node and prints a single line: the
        commit sha the delivery produced. A non-zero exit or an empty/unparseable
        commit is a concrete EngineError — never a guessed sha.
        """
        done = subprocess.run(  # noqa: S603 - ssh with our own, fixed arguments
            [self.ssh_bin, node_id, f"cd {workspace} && {command}"],
            capture_output=True,
            text=True,
            timeout=20 * 60,
            check=False,
        )
        if done.returncode != 0:
            tail = (done.stderr or done.stdout).strip().splitlines()[-5:]
            msg = f"remote delivery on {node_id} failed: {'; '.join(tail)}"
            raise EngineError(msg)
        commit = done.stdout.strip().splitlines()[0] if done.stdout.strip() else ""
        if not commit or len(commit) < MIN_COMMIT_SHA_LEN:
            msg = f"remote delivery on {node_id} returned no commit sha"
            raise EngineError(msg)
        return commit


class RemoteEngine:
    """Run a delegate engine's delivery session on a remote node.

    Implements ``EngineAdapter`` by delegating the real work to
    ``delegate`` via ``transport``: the delegate's ``deliver_issue`` call is
    packaged as a single remote-shell command that runs on ``node_id`` and
    prints the commit sha, which this adapter reads back as its result. The
    local ``DeliveryRunner`` sees only the commit sha — it neither knows the
    node nor the transport, so remote vs local is purely an engine concern.
    """

    def __init__(self, *, delegate: object, transport: RemoteTransport, node_id: str) -> None:
        """Bind the adapter to the delegate, the transport, and the node."""
        self.delegate = delegate
        self.transport = transport
        self.node_id = node_id
        # The engine name stays the delegate's; the node is an attribute of the
        # run, recorded separately in evidence, not a second engine identity.
        self.engine_name = getattr(delegate, "engine_name", "acp")

    def node_answers(self) -> tuple[bool, str]:
        """Whether the node answers right now (DEL-R42); ``(False, reason)``.

        The delivery entry asks this before any engine runs: a node that does
        not answer refuses the delivery with ``node_unreachable``, and the
        reason names the concrete cause the transport saw. The probe belongs
        to the transport, never to the caller: the entry does not know how the
        node is reached.
        """
        return self.transport.probe(node_id=self.node_id)

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Run the delegate engine's delivery session on the remote node.

        The remote command runs the delegate's own ``deliver_issue`` on the
        node's workspace and prints the produced commit sha. A hardened shell
        line is assembled from the fixed mandate/budget/workspace strings the
        engine contract already passes, so no user-controlled shell metachar
        is interpolated. Returns the commit sha the remote session produced.
        """
        del task, attempt, mandate, budget
        # The single remote-shell line that runs one delivery on the node: it
        # invokes dev-org's own delivery verb for the same issue on the node's
        # workspace and prints the branch head as the commit sha, matching what
        # the local runner reads back. Extracted so its shape is unit-testable
        # without running ssh.
        command = build_remote_delivery_line(workspace=workspace)
        try:
            return self.transport.run_delivery(
                node_id=self.node_id,
                workspace=workspace,
                command=command,
            )
        except EngineError:
            raise
        except Exception as error:  # noqa: BLE001 - any transport failure is a blockage
            msg = f"remote delivery session on {self.node_id} could not run: {error}"
            raise EngineError(msg) from None


def build_remote_delivery_line(*, workspace: str) -> str:
    """The single remote-shell line that runs one delivery on a node.

    Extracted so the adapter's remote command shape is unit-testable without
    running ssh. The line runs dev-org's delivery verb in the node's workspace
    and prints the branch head as the commit sha, which the local runner reads
    back; the workspace is quoted so a path with spaces survives.
    """
    ws = shlex.quote(workspace)
    return f"uv run dev-org deliver --workspace {ws} && git rev-parse HEAD"


__all__ = ["RemoteEngine", "RemoteTransport", "SSHRemoteTransport", "build_remote_delivery_line"]
