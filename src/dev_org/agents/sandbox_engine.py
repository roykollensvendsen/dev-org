"""Drive one delivery inside a rented sandbox, using git bundles for trust.

Implements ADR-DEV-024 (epic #198, specification 7.2). This is the engine
that makes a rented, sealed-off machine do a delivery without ever holding a
key that publishes: the repository goes in as a git bundle, the agent works
in the machine, and the result comes back as a git bundle that the hub only
trusts after it is checked.

It is an ``EngineAdapter`` (specification 4.1): the DeliveryRunner knows only
the one-method ``deliver_issue`` contract and never the sandbox or the
transport, so a delivery that runs in a rented machine is pushed, rebased,
verified and opened as a pull request exactly like a local one.

Everything that needs trust stays on the hub: the push, the pull request and
the lease are the DeliveryRunner's, below. The hub's own work is:

1. **Bundle in.** The base commit (the delivery branch's head, which the
   DeliveryRunner created from origin/main) is packed as a git bundle on the
   hub and put into the room through ``SandboxIO``.
2. **Run the agent.** The agent command runs in the cloned checkout inside the
   room and commits its work. The machine itself reports to nobody, so the hub
   writes a progress row to the trace while it works, at least every 60
   seconds.
3. **Bundle out.** The hub asks the room to pack the checkout head back as a
   git bundle and to report its SHA-256.
4. **Check, then trust.** The returned bundle is untrusted. Its SHA-256 is
   compared with the one the machine reported (a damaged transfer is refused),
   it is fetched into a *quarantine ref* -- never straight onto the delivery
   branch -- and it is refused when its base is not the commit that was sent,
   when it carries a submodule, when it holds a link that points out of the
   tree, or when it is larger than the configured size. Nothing in the
   returned tree may switch on a hook, a filter or a Git setting on the hub.
   Only after every check passes is the quarantine head applied to the
   delivery branch, and its sha returned to the runner.

A violation anywhere in step 4 is a ``QuarantineError`` (an ``EngineError``):
the delivery stops and refuses, never landing unchecked on the branch.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import subprocess
import tempfile
import threading
import time
from decimal import Decimal
from typing import TYPE_CHECKING

from dev_org.agents.protocol import EngineError
from dev_org.providers.jobs import ROOM_BUNDLE, ROOM_CHECKOUT, bundle_commit
from dev_org.providers.sandbox_io import SandboxSpec

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.providers.sandbox_io import ExecResult, SandboxIO
    from dev_org.state.models import Attempt, Task

#: The branch the base commit is carried under inside the bundle. The clone in
#: the room checks out exactly this, so the agent starts on the sent base.
BUNDLE_BRANCH = "job"

#: Files that live inside the room. The bundle that comes back is packed here
#: and its SHA-256 is reported beside it, so the hub can tell a damaged
#: transfer from a change the machine really made.
ROOM_RESULT_BUNDLE = "/work/result.bundle"
ROOM_RESULT_SHA256 = "/work/result.sha256"

#: The quarantine ref namespace that the returned bundle is fetched into, never
#: onto the delivery branch. Everything is checked against this ref; only a
#: clean result is applied to the branch.
QUARANTINE_REFS = "refs/dev-org/quarantine"

#: How long one clone-in and one bundle-out may take inside the room. Measured
#: Cathedral (ADR-DEV-024) setup alone is ~124 s; these cover a small repo's
#: clone plus its bundle pack with margin.
_ROOM_GIT_TIMEOUT_S = 600

#: The default cap on a returned bundle in bytes. A bundle carries the base
#: commit's whole history, so the cap is a multiple of what a healthy base
#: bundle can reach, chosen to refuse a pathological return without refusing a
#: real one.
DEFAULT_RESULT_SIZE_LIMIT = 64 * 1024 * 1024

#: The longest interval a progress row may go without reaching the trace: the
#: machine reports to nobody, so the hub writes at least every this many
#: seconds (t-GH-347). The constructor refuses an engine configured slower.
MAX_PROGRESS_INTERVAL_S = 60

#: A Git object id is a 40-character SHA-1 in hex; the quarantine listing parses
#: a blob id out of ``git ls-tree`` output by its length.
_SHA1_HEX_LEN = 40

#: How much room must be left after the engine's budget for the git round trip
#: (clone in, bundle out, quarantine, apply) before the room's own lifetime
#: ends it. The lifetime backstop must never expire mid-delivery.
_GIT_ROUND_TRIP_OVERHEAD_S = 120


class QuarantineError(EngineError):
    """A returned bundle failed a quarantine check and was refused.

    The delivery stops here, never applying an untrusted bundle to the branch.
    The message names the check that refused it so the operator and the next
    attempt know what the returned tree did wrong.
    """


def _git_bin() -> str:
    """The git executable's absolute path (S607: no partial path)."""
    found = shutil.which("git")
    if not found:
        msg = "git is not installed"
        raise EngineError(msg)
    return found


def _git(
    args: Sequence[str], *, cwd: pathlib.Path, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run git with our own, fixed arguments; the caller checks the result.

    ``-c core.hooksPath=/dev/null`` keeps any hook-config of a repository (or
    of a returned tree) from ever running on the hub, so the returned tree
    cannot switch on a hook. ``-c core.fsmonitor=false`` and ``-c init.defaultBranch``
    keep an ambient Git setting or a hub template from surprising a quarantine check.
    """
    argv = [_git_bin(), "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args]
    return subprocess.run(  # noqa: S603 - git with our own arguments
        argv,
        cwd=cwd,
        capture_output=True,
        text=True,
        input=input_text,
        timeout=_ROOM_GIT_TIMEOUT_S,
        check=False,
    )


def _sha256_hex(path: pathlib.Path) -> str:
    """The SHA-256 of a file's bytes, in hex."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_out(args: Sequence[str], *, cwd: pathlib.Path) -> str:
    """Run a git command the caller expects to succeed; return stdout."""
    done = _git(args, cwd=cwd)
    if done.returncode != 0:
        msg = f"git {' '.join(map(str, args))} failed: {done.stderr.strip()[-200:]}"
        raise RuntimeError(msg)
    return done.stdout


def _git_ok(args: Sequence[str], *, cwd: pathlib.Path) -> bool:
    """Run a git command; True when it exits zero."""
    done = _git(args, cwd=cwd)
    return done.returncode == 0


class SandboxEngine:
    """An engine adapter that runs a delivery in a rented sandbox.

    Implements the ``EngineAdapter.deliver_issue`` contract by driving a
    ``SandboxIO`` room: the base bundle goes in, the agent runs, the resulting
    bundle comes back, every quarantine check passes, and the returned head is
    applied to the delivery branch. The core knows only the contract.
    """

    engine_name = "sandbox"

    def __init__(  # noqa: PLR0913 - the engine's configurable sandbox facts
        self,
        *,
        sandbox: SandboxIO,
        agent_command: Sequence[str],
        image: str,
        size: str,
        size_limit_s: int = DEFAULT_RESULT_SIZE_LIMIT,
        trace: pathlib.Path | None = None,
        event_sink: Callable[[dict[str, object]], None] | None = None,
        progress_interval_s: int = MAX_PROGRESS_INTERVAL_S,
    ) -> None:
        """Bind the engine to the sandbox backend and the agent it drives.

        ``sandbox`` is the ``SandboxIO`` backend (the stand-in in tests, a
        real rental in production). ``agent_command`` is the shell line that
        runs the agent inside the cloned checkout: the agent works and commits,
        and the hub packs the result home. ``image`` and ``size`` name the room
        to create. ``size_limit_s`` refuses a returned bundle larger than this.
        ``trace`` and ``event_sink`` are the observability sinks: the engine
        writes a ``task.progress`` row at least every ``progress_interval_s``
        while the machine works, because the machine reports to nobody. The
        interval must not exceed 60 seconds (t-GH-347 pins a progress row every
        60 seconds at the latest).
        """
        self.sandbox = sandbox
        self.agent_command = list(agent_command)
        self.image = image
        self.size = size
        self.size_limit_s = size_limit_s
        self.trace = trace
        self.event_sink = event_sink
        self.progress_interval_s = progress_interval_s
        if progress_interval_s <= 0:
            msg = f"progress_interval_s must be positive, not {progress_interval_s}"
            raise ValueError(msg)
        if progress_interval_s > MAX_PROGRESS_INTERVAL_S:
            msg = f"a progress row must reach the trace every 60 s at most, not {progress_interval_s} s"
            raise ValueError(msg)

    # -- the engine contract -------------------------------------------------

    def session_usage(self) -> object | None:
        """What the delivered session reported it used, or None.

        The sandbox engine runs the agent in a rented machine whose cost is
        only read back after the room ends; the delivery itself reports no
        usage row, so the core records the session with the fields it knows
        (LOG-R24). This keeps the ``EngineAdapter`` protocol complete.
        """
        return None

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Run one delivery in a rented sandbox; return the checked commit sha.

        See the module docstring for the full sequence. Returns the head sha of
        the applied branch -- the value the DeliveryRunner pushes and verifies.
        Raises ``QuarantineError`` on any returned-bundle violation and
        ``EngineError`` when the agent produces no commit.
        """
        workspace_path = pathlib.Path(workspace)
        base = _git_out(["rev-parse", "HEAD"], cwd=workspace_path).strip()
        budget_s = int("".join(c for c in budget if c.isdigit()) or 300)
        head: str | None = None
        resource_id = ""
        self._emit_progress(task, "preparing the delivery bundle")
        with tempfile.TemporaryDirectory(prefix="dev-org-sandbox-engine-") as work:
            work_dir = pathlib.Path(work)
            base_bundle = work_dir / "repo-in.bundle"
            result_bundle = work_dir / "repo-out.bundle"
            bundle_commit(workspace_path, base, base_bundle)
            resource_id = self._create_room(task=task, attempt=attempt, base=base, budget_s=budget_s)
            try:
                self.sandbox.put(resource_id=resource_id, local=base_bundle, remote=ROOM_BUNDLE)
                self._run_agent(resource_id=resource_id, task=task, mandate=mandate, budget_s=budget_s)
                self._pack_result(resource_id=resource_id, task=task)
                reported = self._reported_sha256(resource_id=resource_id, task=task)
                received = self.sandbox.get(
                    resource_id=resource_id, remote=ROOM_RESULT_BUNDLE, local=result_bundle
                )
                if reported != received or reported != _sha256_hex(result_bundle):
                    msg = (
                        "the returned bundle's SHA-256 does not match the one the machine "
                        "reported; the transfer was damaged or the room lied"
                    )
                    raise QuarantineError(msg)
                head = self._apply_returned_bundle(
                    result_bundle=result_bundle,
                    workspace=workspace_path,
                    task=task,
                    base=base,
                )
            finally:
                self._end_room(resource_id)
        if not head:
            msg = "the sandbox produced no commit to deliver"
            raise EngineError(msg)
        return head

    # -- the sandbox round trip ----------------------------------------------

    def _create_room(self, *, task: Task, attempt: Attempt, base: str, budget_s: int) -> str:
        """Make the room the delivery runs in, under a stable idempotency key.

        The key names the issue and the base commit, so a create that failed at
        the front end (the room made but its answer lost) is found again by the
        same key and never makes a second room. The room is sealed off: closed
        network and a ``dev-org`` label.

        Its lifetime is the engine's budget plus the git round trip, so the
        room's own backstop never expires while the delivery is still working
        or being checked. A sandbox that cannot do the round trip is a
        concrete blockage, never a weaker room.
        """
        key = f"devorg-engine-{task.id}-{base[:12]}-{attempt.id[:8]}"
        spec = SandboxSpec(
            image=self.image,
            size=self.size,
            network="deny_all",
            lifetime_s=budget_s + _GIT_ROUND_TRIP_OVERHEAD_S,
            cap_usd=Decimal("10.00"),
            labels=(("dev-org", "sandbox-engine"), ("dev-org-key", key)),
            required=frozenset({"put", "get", "exec"}),
        )
        return self.sandbox.create(spec=spec, idempotency_key=key)

    def _run_agent(self, *, resource_id: str, task: Task, mandate: str, budget_s: int) -> None:
        """Clone the base bundle into the room and run the agent on it.

        The agent command is the caller's own engine line; it works in the
        cloned checkout and commits. The room is on a closed network, so it
        reaches nothing the hub did not give it. The hub writes a progress row
        at least every ``progress_interval_s`` because the machine reports to
        nobody.
        """
        del mandate
        clone = self.sandbox.exec(
            resource_id=resource_id,
            argv=["git", "clone", "--quiet", "--branch", BUNDLE_BRANCH, ROOM_BUNDLE, ROOM_CHECKOUT],
            timeout_s=_ROOM_GIT_TIMEOUT_S,
        )
        if clone.exit_code != 0 or clone.timed_out:
            msg = f"the sandbox could not unpack the repository: {clone.output_tail.strip()[-200:]}"
            raise EngineError(msg)
        self._work_in_room(resource_id=resource_id, task=task, budget_s=budget_s)

    def _work_in_room(self, *, resource_id: str, task: Task, budget_s: int) -> None:
        """Run the agent command in the checkout, journaling progress as it goes.

        The agent command's ``exec`` blocks until the agent finishes (or its own
        time limit ends). While it runs, a background watchdog writes a
        ``task.progress`` row at least every ``progress_interval_s``, because
        the machine reports to nobody. A timed-out or failed agent is a
        blockage.
        """
        results: list[ExecResult] = []
        finished = threading.Event()
        failure: list[BaseException] = []

        def _run() -> None:
            try:
                results.append(
                    self.sandbox.exec(
                        resource_id=resource_id,
                        argv=self.agent_command,
                        timeout_s=budget_s,
                        cwd=ROOM_CHECKOUT,
                    )
                )
            except BaseException as error:  # noqa: BLE001 - surfaced below
                failure.append(error)
            finally:
                finished.set()

        thread = threading.Thread(target=_run, name=f"sandbox-agent-{task.id}", daemon=True)
        self._emit_progress(task, "the agent is working in the sandbox")
        thread.start()
        while not finished.is_set():
            thread.join(timeout=self.progress_interval_s)
            if not finished.is_set():
                self._emit_progress(task, "the agent is still working in the sandbox")
        thread.join()
        if failure:
            raise EngineError(str(failure[0])) from None
        ran = results[0]
        if ran.timed_out:
            self._emit_progress(task, "the agent ran out of time in the sandbox")
            msg = "the agent in the sandbox ran out of time"
            raise EngineError(msg)
        if ran.exit_code != 0:
            msg = f"the agent in the sandbox failed: {ran.output_tail.strip()[-200:]}"
            raise EngineError(msg)

    def _pack_result(self, *, resource_id: str, task: Task) -> None:
        """Pack the checkout head back as a git bundle, on the hub's control."""
        del task
        done = self.sandbox.exec(
            resource_id=resource_id,
            argv=["git", "bundle", "create", ROOM_RESULT_BUNDLE, "--all"],
            timeout_s=_ROOM_GIT_TIMEOUT_S,
            cwd=ROOM_CHECKOUT,
        )
        if done.exit_code != 0:
            msg = f"the sandbox could not pack its result: {done.output_tail.strip()[-200:]}"
            raise EngineError(msg)

    def _reported_sha256(self, *, resource_id: str, task: Task) -> str:
        """The SHA-256 the machine reports beside its returned bundle."""
        del task
        done = self.sandbox.exec(
            resource_id=resource_id,
            argv=["sha256sum", ROOM_RESULT_BUNDLE],
            timeout_s=_ROOM_GIT_TIMEOUT_S,
            cwd=ROOM_CHECKOUT,
        )
        if done.exit_code != 0:
            msg = f"the sandbox did not report a hash: {done.output_tail.strip()[-200:]}"
            raise EngineError(msg)
        return str(done.output_tail.strip().split()[0])

    # -- quarantine: check, then trust ---------------------------------------

    def _apply_returned_bundle(
        self, *, result_bundle: pathlib.Path, workspace: pathlib.Path, task: Task, base: str
    ) -> str:
        """Check the returned bundle and, only if clean, apply it to the branch.

        The bundle is fetched into a quarantine ref, never onto the delivery
        branch. Every check passes against that ref, and only a clean result is
        fast-forwarded onto the local branch so the DeliveryRunner sees the
        commit. Because a quarantine fetch and a ``--ff-only`` merge never run
        a worktree hook (see ``_git``), the returned tree can never switch on a
        hook on the hub.
        """
        size = result_bundle.stat().st_size
        if size > self.size_limit_s:
            msg = f"the returned bundle is {size} bytes, over the {self.size_limit_s}-byte limit"
            raise QuarantineError(msg)
        # Fetch the returned bundle into a quarantine ref in the delivery
        # repository itself, never onto the delivery branch. ``git fetch`` runs
        # no worktree hook and adds objects to the shared object store, so the
        # head is then present for the --ff-only merge below; the quarantine ref
        # is the boundary that keeps an unchecked result off the branch.
        ref = f"{QUARANTINE_REFS}/{task.id}"
        fetched = _git(
            ["fetch", "--quiet", "--no-tags", str(result_bundle), f"{BUNDLE_BRANCH}:{ref}"], cwd=workspace
        )
        if fetched.returncode != 0 or not _git_ok(["show-ref", "--verify", ref], cwd=workspace):
            msg = "the returned bundle could not be fetched into quarantine"
            raise QuarantineError(msg)
        head = _git_out(["rev-parse", f"{ref}^{{commit}}"], cwd=workspace).strip()
        parent = _git(["rev-parse", f"{ref}^"], cwd=workspace)
        if parent.returncode != 0 or parent.stdout.strip() != base:
            msg = f"the returned bundle's base is not the sent commit {base}"
            raise QuarantineError(msg)
        self._quarantine_tree(repo=workspace, ref=ref)
        # Only after every check pass: fast-forward the delivery branch onto the
        # returned head. ``--ff-only`` never rewrites history and never runs a
        # hook, so the returned commit lands only because it was argued clean.
        apply = _git(["merge", "--ff-only", ref], cwd=workspace)
        if apply.returncode != 0:
            msg = f"the clean returned head {head} could not be applied to the branch"
            raise QuarantineError(msg)
        _git(["update-ref", "-d", ref], cwd=workspace)
        return _git_out(["rev-parse", "HEAD"], cwd=workspace).strip()

    def _quarantine_tree(self, *, repo: pathlib.Path, ref: str) -> None:
        """Refuse a returned tree that could touch the hub's Git or escape it.

        Every rule is checked against the quarantine ref's committed tree, never
        by running the returned code:

        - a ``.gitmodules`` file names submodules, which a rented machine could
          use to smuggle a link out of the tree -- refused;
        - a ``.git`` path inside the tree (or a ``.git/config``) would let the
          returned tree reach into or reconfigure the hub's repository --
          refused;
        - a ``.gitattributes`` line that sets a ``filter`` could make git run a
          returned-tree process on the hub -- refused;
        - a symbolic link whose target escapes the tree -- refused.

        Each refusal is a ``QuarantineError`` naming the offending path.
        """
        ls_tree = _git(["ls-tree", "-r", "-l", ref], cwd=repo)
        if ls_tree.returncode != 0:
            msg = "the returned tree could not be listed"
            raise QuarantineError(msg)
        for line in ls_tree.stdout.splitlines():
            parts = line.split("\t")
            meta = parts[0].split() if parts else []
            name = parts[-1] if len(parts) > 1 else ""
            mode = meta[0] if meta else ""
            sha = next((p for p in meta if len(p) == _SHA1_HEX_LEN), "")
            if mode == "120000" and sha:
                target = _git(["cat-file", "blob", sha], cwd=repo).stdout
                if _escapes_tree(target.strip()):
                    msg = f"the returned tree holds a link that points out of it: {name} -> {target.strip()}"
                    raise QuarantineError(msg)
                continue
            if name in {".git", ".gitmodules"}:
                msg = f"the returned tree carries a submodule or a .git: {name}"
                raise QuarantineError(msg)
            if name == ".gitattributes":
                blob = _git(["cat-file", "blob", sha], cwd=repo).stdout
                if _attributes_switch_configure(blob):
                    msg = f"the returned tree's .gitattributes would switch a filter on the hub: {name}"
                    raise QuarantineError(msg)
            if name == ".git/config":
                msg = f"the returned tree carries a Git config that could switch a setting: {name}"
                raise QuarantineError(msg)

    def _end_room(self, resource_id: str) -> None:
        """End the room, whatever happened; a leftover room costs money."""
        if not resource_id:
            return
        try:
            self.sandbox.end(resource_id)
        except Exception:  # noqa: BLE001 - ending is best-effort; the lifetime backstop stays
            return

    # -- observability: the hub reports the machine's work -------------------

    def _emit_progress(self, task: Task, text: str) -> None:
        """Write one ``task.progress`` row to the trace and the event sink.

        The sandbox engine's heartbeat: the machine reports to nobody (ADR-DEV-
        024), so the hub must. A row is written at least every
        ``progress_interval_s`` while the agent works -- the follow view and the
        work view already understand this shape.
        """
        record: dict[str, object] = {
            "event_type": "task.progress",
            "task_id": task.id,
            "title": task.title,
            "organization_id": task.organization_id,
            "project_id": task.project_id,
            "source": self.engine_name,
            "occurred_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "payload": {"text": text, "agent_reported": True, "node": "sandbox"},
        }
        if self.trace is not None:
            try:
                with self.trace.open("a", encoding="utf-8") as handle:
                    handle.write(f"{json.dumps(record)}\n")
            except OSError:
                pass
        if self.event_sink is not None:
            try:
                self.event_sink(record)
            except Exception:  # noqa: BLE001 - a trace write never fails the delivery
                return


def _escapes_tree(target: str) -> bool:
    """True when a git symlink target escapes the delivery tree.

    An absolute target always escapes. A relative target with a ``..``
    component may climb out of the tree, so it is refused too: the hub can
    never be sure such a link stays inside.
    """
    candidate = pathlib.PurePosixPath(target)
    if candidate.is_absolute():
        return True
    return any(part == ".." for part in candidate.parts)


def _attributes_switch_configure(blob: str) -> bool:
    """True when a ``.gitattributes`` would configure a filter on the hub.

    A filter attribute is the one Git knob a committed file can steer: it names
    a driver command. Refusing any line that sets ``filter`` means the returned
    tree can never make git run its own process on the hub. Patterns for
    whitespace, diff and the like cannot run a command, so they are harmless.
    """
    for line in blob.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if any(token.strip().startswith("filter=") for token in stripped.split()):
            return True
    return False


__all__ = [
    "BUNDLE_BRANCH",
    "DEFAULT_RESULT_SIZE_LIMIT",
    "QUARANTINE_REFS",
    "ROOM_RESULT_BUNDLE",
    "ROOM_RESULT_SHA256",
    "QuarantineError",
    "SandboxEngine",
    "_attributes_switch_configure",
    "_escapes_tree",
]
