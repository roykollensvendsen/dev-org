"""Remote-node dispatch as an engine adapter (specification 4.1, ADR-DEV-037).

An engine adapter owns *how* its engine really works. Whether a delivery's
engine session runs on this machine or on a rented remote node is a property
of how the engine runs, so remote dispatch is an engine-layer concern, never
a new lease and never core knowledge of a transport.

``RemoteEngine`` implements the existing ``EngineAdapter`` contract: it runs
the delivery for the task's issue on a remote node through an injectable
``RemoteTransport``, brings the commit that run made back into the hub's
workspace, and returns its sha. The delivery entry keeps its durable,
task-keyed lease untouched (ADR-DEV-016), so a remote run inherits the exact
same single-owner and ownership guarantees as a local one; DeliveryRunner,
verification, rebasing, push, open-PR, and the verified-head record are
unchanged, so a remote run is pushed and verified identically to a local run
(issue #201, issue #292).

The transport is injectable so the adapter is testable with a deterministic
double and a real TEE rental (Targon / Hippius) is not required until Roy's
yes and a set cap exist (bittensor-compute skill).
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from dev_org.core.adapter_contracts.engine import EngineError, SessionUsage

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.state.models import Attempt, Task

#: The shortest unambiguous commit sha a remote node may report back.
MIN_COMMIT_SHA_LEN = 7

#: How long one remote delivery may run before it is stopped on the node.
REMOTE_TIMEOUT_S = 20 * 60

#: How long the stop command sent after a timeout may take.
STOP_TIMEOUT_S = 60


@runtime_checkable
class RemoteTransport(Protocol):
    """Run one delivery session on a remote node and say where its commit lives.

    The transport owns the connection detail (ssh command line, authentication,
    attestation); the adapter owns only that it runs the delivery remotely,
    reads back the commit sha and fetches it home. A transport that cannot
    reach or complete on the node raises ``EngineError``.
    """

    def run_delivery(
        self,
        *,
        node_id: str,
        workspace: str,
        #: The shell line that runs the delivery on the node.
        command: str,
        #: The shell line that stops that delivery if it outlives its time.
        stop_command: str,
    ) -> str:
        """Run ``command`` for one delivery on ``node_id``; return the commit sha."""
        ...

    def fetch_source(self, *, node_id: str, workspace: str) -> str:
        """The git address the hub fetches the node's commit from."""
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

    def __init__(
        self,
        *,
        ssh_bin: str | None = None,
        run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        timeout_s: float = REMOTE_TIMEOUT_S,
    ) -> None:
        """Bind the transport to the ssh executable and the process runner."""
        self.ssh_bin = ssh_bin or self._find_ssh()
        self._run: Callable[..., Any] = run or subprocess.run
        self.timeout_s = timeout_s

    @staticmethod
    def _find_ssh() -> str:
        """The ssh executable's absolute path (S607: no partial path)."""
        found = shutil.which("ssh")
        if not found:
            msg = "ssh is not installed; cannot dispatch a delivery to a remote node"
            raise EngineError(msg)
        return found

    def run_delivery(self, *, node_id: str, workspace: str, command: str, stop_command: str) -> str:
        """Run one delivery script on the node and return its commit sha.

        The command runs over ssh on the node and prints a single line: the
        commit sha the delivery produced. A non-zero exit or an empty/unparseable
        commit is a concrete EngineError, never a guessed sha. A run that
        outlives its time is stopped on the node too, because ending the local
        ssh call alone would leave it running, and billing, there.
        """
        ws = shlex.quote(workspace)
        try:
            done = self._run(
                [self.ssh_bin, node_id, f"cd {ws} && {command}"],
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            stopped = self._stop(node_id=node_id, workspace=ws, stop_command=stop_command)
            msg = f"remote delivery on {node_id} timed out after {self.timeout_s:.0f}s; {stopped}"
            raise EngineError(msg) from None
        if done.returncode != 0:
            tail = (done.stderr or done.stdout).strip().splitlines()[-5:]
            msg = f"remote delivery on {node_id} failed: {'; '.join(tail)}"
            raise EngineError(msg)
        lines = done.stdout.strip().splitlines()
        commit = lines[-1].strip() if lines else ""
        if not commit or len(commit) < MIN_COMMIT_SHA_LEN:
            msg = f"remote delivery on {node_id} returned no commit sha"
            raise EngineError(msg)
        return commit

    def _stop(self, *, node_id: str, workspace: str, stop_command: str) -> str:
        """Send the stop command to the node; say whether it was confirmed."""
        try:
            done = self._run(
                [self.ssh_bin, node_id, f"cd {workspace} && {stop_command}"],
                capture_output=True,
                text=True,
                timeout=STOP_TIMEOUT_S,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as error:
            return f"the stop command could not reach the node ({error}); stop it by hand"
        if done.returncode != 0:
            return "the stop command found nothing running or failed; check the node by hand"
        return "the run on the node was stopped"

    def fetch_source(self, *, node_id: str, workspace: str) -> str:
        """The scp-like ssh address of the node's workspace, for ``git fetch``."""
        return f"{node_id}:{workspace}"


class RemoteEngine:
    """Run a delivery session on a remote node and bring its commit home.

    Implements ``EngineAdapter``: the task's issue is packaged as a single
    remote-shell command that runs on ``node_id`` and prints the commit sha;
    the adapter then fetches that commit into the hub's workspace and moves
    the delivery branch onto it, so the local ``DeliveryRunner`` pushes the
    node's work. The runner neither knows the node nor the transport, so
    remote vs local is purely an engine concern.
    """

    def __init__(
        self,
        *,
        delegate: object,
        transport: RemoteTransport,
        node_id: str,
        run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        """Bind the adapter to the delegate, the transport, and the node."""
        self.delegate = delegate
        self.transport = transport
        self.node_id = node_id
        self._run: Callable[..., Any] = run or subprocess.run
        # The engine name stays the delegate's; the node is an attribute of the
        # run, recorded separately in evidence, not a second engine identity.
        self.engine_name = getattr(delegate, "engine_name", "acp")

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Run the task's delivery on the remote node and bring its commit home.

        The remote line names the task's issue, so the node delivers the same
        issue the hub leased. Returns the commit sha the remote session
        produced, once it is the head of the hub's delivery branch.
        """
        del attempt, mandate, budget
        issue = remote_issue_number(task)
        command = build_remote_delivery_line(workspace=workspace, issue=issue)
        stop_command = build_remote_stop_line(issue=issue)
        try:
            commit = self.transport.run_delivery(
                node_id=self.node_id,
                workspace=workspace,
                command=command,
                stop_command=stop_command,
            )
            source = self.transport.fetch_source(node_id=self.node_id, workspace=workspace)
        except EngineError:
            raise
        except Exception as error:  # noqa: BLE001 - any transport failure is a blockage
            msg = f"remote delivery session on {self.node_id} could not run: {error}"
            raise EngineError(msg) from None
        self._bring_home(workspace=workspace, source=source, commit=commit)
        return commit

    def _bring_home(self, *, workspace: str, source: str, commit: str) -> None:
        """Fetch the node's commit and fast-forward the hub's branch onto it."""
        self._git(workspace, "fetch", "--quiet", source, "HEAD")
        fetched = self._git(workspace, "rev-parse", "FETCH_HEAD")
        if not fetched.startswith(commit) and not commit.startswith(fetched):
            msg = f"the node {self.node_id} reported commit {commit} but its head is {fetched}"
            raise EngineError(msg)
        self._git(workspace, "merge", "--ff-only", "--quiet", fetched)

    def _git(self, workspace: str, *args: str) -> str:
        """Run git in the hub's workspace; a failure is a concrete EngineError."""
        git = shutil.which("git") or "git"
        done = self._run(
            [git, "-C", workspace, *args], capture_output=True, text=True, check=False, timeout=120
        )
        if done.returncode != 0:
            tail = (done.stderr or done.stdout).strip().splitlines()[-3:]
            msg = f"bringing the commit home from {self.node_id} failed at git {args[0]}: {'; '.join(tail)}"
            raise EngineError(msg)
        return str(done.stdout).strip()

    def session_usage(self) -> SessionUsage | None:
        """No local usage figure: the session ran on the node, not on this clock.

        A remote delivery session runs inside the node's own dev-org, so the
        local adapter has no token report or measured latency to vouch for; the
        session still journaled its own record on the node. ``None`` keeps the
        local record's usage unknown instead of fabricating it (LOG-R24).
        """
        return None


def remote_issue_number(task: Task) -> str:
    """The issue number the node delivers, read from the task's board id."""
    external = str(getattr(task, "external_id", "") or "")
    number = external.rsplit("-", 1)[-1]
    if not number.isdigit():
        msg = f"the task {getattr(task, 'id', '?')} names no issue number to deliver remotely"
        raise EngineError(msg)
    return number


def build_remote_delivery_line(*, workspace: str, issue: str) -> str:
    """The single remote-shell line that runs one delivery on a node.

    Extracted so the adapter's remote command shape is unit-testable without
    running ssh. The line runs dev-org's delivery verb for the named issue in
    the node's workspace and prints the branch head as the commit sha, which
    the local runner reads back; the workspace is quoted so a path with
    spaces survives.
    """
    ws = shlex.quote(workspace)
    return f"uv run dev-org deliver {shlex.quote(issue)} --workspace {ws} && git rev-parse HEAD"


def build_remote_stop_line(*, issue: str) -> str:
    """The remote-shell line that stops a timed-out delivery of ``issue``.

    The bracket keeps the pattern from matching the shell that runs it.
    """
    return f"pkill -TERM -f -- {shlex.quote(f'dev-org [d]eliver {issue} ')}"


__all__ = [
    "RemoteEngine",
    "RemoteTransport",
    "SSHRemoteTransport",
    "build_remote_delivery_line",
    "build_remote_stop_line",
    "remote_issue_number",
]
