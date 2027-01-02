"""The hub's check of what a rented node sends back, before anything is pushed (DEL-R57, issue #6839).

A rented node runs only the engine; its commits are fetched into the hub's
working copy, and the hub pushes them. Before that push the hub checks the
node's work in two ways. ``from_base``: every new commit descends from the
attempt's base and brings in no history of its own, so a merge of another
base is refused. ``inside_working_copy``: no changed path can reach outside
the working copy, through a link pointing out of it or a nested repository.

Work that fails is refused with an ``EngineError`` that names the check, so
the attempt ends before its push, and the commits stay on the branch in the
working copy (DEL-R37).
"""

from __future__ import annotations

import posixpath
import shutil
import subprocess
from typing import TYPE_CHECKING, Any

from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    from collections.abc import Callable

#: The two checks, as their refusals name them.
FROM_BASE = "from_base"
INSIDE_WORKING_COPY = "inside_working_copy"
#: Git's file modes for a link and for a nested repository.
_LINK_MODE = "120000"
_NESTED_REPO_MODE = "160000"
#: A raw diff row names two modes and two objects before its status.
_RAW_FIELDS = 4
#: How long one git call of the check may take before the check gives up (DEL-R51).
_GIT_TIMEOUT_S = 120


class NodeWorkRefusedError(EngineError):
    """The node's work failed one of the hub's checks; ``check`` names which."""

    def __init__(self, check: str, node_id: str, detail: str) -> None:
        """Name the check and the node in the message the attempt ends with."""
        super().__init__(f"the hub's check {check} refused the work of node {node_id}: {detail}")
        self.check = check


def _git_in(workspace: str, run: Callable[..., Any]) -> Callable[..., str]:
    """A git runner in ``workspace``; a failed git call is an ``EngineError``."""
    git = shutil.which("git") or "git"

    def call(*args: str) -> str:
        try:
            done = run(
                [git, "-C", workspace, *args],
                capture_output=True,
                text=True,
                check=False,
                timeout=_GIT_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            msg = f"the hub could not check the node's work: git {args[0]} took over {_GIT_TIMEOUT_S} s"
            raise EngineError(msg) from None
        if done.returncode != 0:
            msg = f"the hub could not check the node's work: git {args[0]} failed: {done.stderr.strip()}"
            raise EngineError(msg)
        return str(done.stdout)

    return call


def foreign_commit(git: Callable[..., str], base: str) -> str | None:
    """The reason the new commits do not all start from the base, or None.

    The head must descend from the base, and every commit in base..HEAD must
    lie on a line of descent from it: a commit of another history, merged
    in, lies off that line.
    """
    head = git("rev-parse", "HEAD").strip()
    if git("rev-list", "--count", base, "--not", head).strip() != "0":
        return f"the head {head[:12]} does not start from the attempt's base {base[:12]}"
    new = git("rev-list", f"{base}..{head}").split()
    descended = set(git("rev-list", "--ancestry-path", f"{base}..{head}").split())
    foreign = [commit for commit in new if commit not in descended]
    if foreign:
        return f"commit {foreign[0][:12]} does not start from the attempt's base {base[:12]}"
    return None


def _link_escapes(target: str) -> bool:
    """Whether a link's target points outside the working copy it sits in."""
    return target.startswith("/") or posixpath.normpath(target).startswith("..")


def _escaping_path(git: Callable[..., str], row: str) -> str | None:
    """The reason one changed path reaches outside the working copy, or None."""
    info, _, path = row.partition("\t")
    fields = info.split()
    if len(fields) < _RAW_FIELDS:
        return None
    mode, blob = fields[1], fields[3]
    if mode == _NESTED_REPO_MODE:
        return f"{path} is a nested repository"
    if mode == _LINK_MODE and _link_escapes(link := git("cat-file", "blob", blob).strip()):
        return f"{path} links outside the working copy, to {link}"
    return None


def escaping_path(git: Callable[..., str], base: str) -> str | None:
    """The first changed path since the base that reaches outside the working copy, or None."""
    rows = git("diff", "--raw", "--no-renames", "--no-abbrev", base, "HEAD").splitlines()
    return next((reason for row in rows if (reason := _escaping_path(git, row))), None)


def check_node_work(
    workspace: str, base: str, node_id: str, run: Callable[..., Any] = subprocess.run
) -> None:
    """Refuse the work in ``workspace`` unless it passes both checks against ``base``."""
    git = _git_in(workspace, run)
    if (why := foreign_commit(git, base)) is not None:
        raise NodeWorkRefusedError(FROM_BASE, node_id, why)
    if (why := escaping_path(git, base)) is not None:
        raise NodeWorkRefusedError(INSIDE_WORKING_COPY, node_id, why)


class CheckedNodeEngine:
    """A rented node's engine whose work the hub checks before the runner sees it.

    It notes the head of the working copy before the node runs, as the
    attempt's base, and checks the node's commits against it once they are
    home. Everything else is the wrapped engine's own.
    """

    def __init__(self, engine: object, node_id: str, run: Callable[..., Any] = subprocess.run) -> None:
        """Wrap the node's engine; ``run`` is the process runner git is called through."""
        self.engine = engine
        self.node_id = node_id
        self._run = run

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Run the node's delivery, then refuse its work unless it passes the checks."""
        base = _git_in(workspace, self._run)("rev-parse", "HEAD").strip()
        commit: str = self.engine.deliver_issue(  # type: ignore[attr-defined]
            task=task, attempt=attempt, mandate=mandate, budget=budget, workspace=workspace
        )
        check_node_work(workspace, base, self.node_id, self._run)
        return commit

    def session_usage(self) -> object | None:
        """The wrapped engine's usage report, or None when it keeps none."""
        usage = getattr(self.engine, "session_usage", None)
        return usage() if callable(usage) else None

    def __getattr__(self, name: str) -> object:
        """Every other attribute is the wrapped engine's: its name, usage and model."""
        return getattr(self.engine, name)
