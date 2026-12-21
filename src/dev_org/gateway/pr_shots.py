"""Before and after pictures of the view on a pull request (issue #1416).

When a delivery's pull request changes the terminal view, the pictures of
every screen from main (before) and from the pull request's head (after)
are pushed to a branch of their own, ``pr-shots``, and a comment on the pull
request shows them side by side. ``gh`` cannot attach an image to a comment,
but the repository is public, so a picture on a branch is linked by its raw
address.

Taking pictures never fails the delivery: a failure is written to the trace
and the pull request is told the pictures are missing.
"""

from __future__ import annotations

import base64
import json
import re
import shlex
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

#: The branch every pull request's pictures are pushed to.
BRANCH = "pr-shots"
#: A pull request that changes a file under this folder gets pictures.
VIEW_FOLDER = "src/dev_org/tui/"

#: What taking or posting pictures may raise; none of it fails the delivery.
FAILURES = (OSError, subprocess.SubprocessError, RuntimeError, ValueError, KeyError, TypeError)

#: The Python the pictures are drawn with, in a checkout of main or of a head.
#: Every optional dependency is installed, because importing ``dev_org.state``
#: needs the database driver; without it main drew nothing (issue #1844).
PYTHON = ("uv", "run", "--all-extras", "python")

#: A line that names a Python error, such as ``ModuleNotFoundError: ...``.
ERROR_LINE = re.compile(r"^[A-Za-z_][\w.]*(Error|Exception)\b")

Runner = Callable[[Sequence[str], Path], None]
Trace = Callable[[dict[str, object]], None]


class ShotsHost(Protocol):
    """What the pictures need from the forge: a file on a branch and a comment."""

    repo: str

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        """Write one file on a branch, making the branch when it is missing."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on a pull request."""
        ...


def wants_shots(files: Sequence[str]) -> bool:
    """Whether a pull request changing these files changes the view."""
    return any(f.startswith(VIEW_FOLDER) for f in files)


def take(checkout: Path, out: Path, runner: Runner) -> dict[str, bytes]:
    """The pictures of each screen as drawn by the code in ``checkout``.

    The runner runs one command in a folder and raises when it fails; the
    caller gives it, so this module never starts a process of its own.
    """
    runner([*PYTHON, "-m", "dev_org.tui.shots", str(out)], checkout)
    return {p.stem: p.read_bytes() for p in sorted(out.glob("*.svg"))}


@dataclass(frozen=True)
class Comparison:
    """The screens whose pictures differ, and those that are the same."""

    changed: tuple[str, ...]
    unchanged: tuple[str, ...]


def compare(before: Mapping[str, bytes], after: Mapping[str, bytes]) -> Comparison:
    """Sort the screens into changed and unchanged, by their pictures' bytes."""
    names = list(dict.fromkeys([*before, *after]))
    changed = tuple(n for n in names if before.get(n) != after.get(n))
    return Comparison(changed, tuple(n for n in names if n not in changed))


def folder_for(pr: str, head: str) -> str:
    """The folder on the pictures branch for one head of one pull request."""
    return f"pr-{pr.removeprefix('#')}/{head[:12]}"


def raw_url(repo: str, path: str) -> str:
    """The raw address of a picture; ``sanitize`` makes GitHub serve an SVG as an image."""
    return f"https://raw.githubusercontent.com/{repo}/{BRANCH}/{path}?sanitize=true"


def comment_body(repo: str, folder: str, head: str, comparison: Comparison) -> str:
    """The comment: changed screens side by side, unchanged ones only named.

    When no screen changed, the comment is one line with no pictures (issue #1422).
    """
    if not comparison.changed:
        names = ", ".join(comparison.unchanged)
        return f"No screen of the view changed at {head[:12]}: {names} look the same before and after.\n"
    lines = [f"### Pictures of the view at {head[:12]}", ""]
    lines += ["| Screen | Before | After |", "| --- | --- | --- |"]
    for name in comparison.changed:
        before = f"![{name} before]({raw_url(repo, f'{folder}/before/{name}.svg')})"
        after = f"![{name} after]({raw_url(repo, f'{folder}/after/{name}.svg')})"
        lines.append(f"| {name} | {before} | {after} |")
    if comparison.unchanged:
        lines += ["", "Unchanged: " + ", ".join(comparison.unchanged) + "."]
    return "\n".join(lines) + "\n"


def missing_body(head: str, reason: str) -> str:
    """The comment that says the pictures are missing, and why.

    The missing piece is named in one line first, before the full reason
    with its traceback (issue #1844).
    """
    return (
        f"### Pictures of the view at {head[:12]} are missing\n\n"
        f"**Missing:** {missing_piece(reason)}\n\n"
        f"This pull request changes the view, but its pictures could not be taken:\n\n"
        f"```\n{reason}\n```\n"
    )


def missing_piece(reason: str) -> str:
    """The one line of a failure that names what is missing: its last error line."""
    lines = [line.strip() for line in reason.splitlines() if line.strip()]
    errors = [line for line in lines if ERROR_LINE.match(line)]
    if errors:
        return errors[-1]
    return lines[-1] if lines else "an unknown failure"


@dataclass(frozen=True)
class Delivery:
    """One head of one pull request, and the checkouts of main and of that head."""

    pr: str
    head: str
    main_checkout: Path
    head_checkout: Path


def post(host: ShotsHost, delivery: Delivery, trace: Trace, runner: Runner) -> bool:
    """Push the pictures and comment on the pull request; never raise.

    Each head gets a folder and a comment of its own, so a new push adds a
    new comment and the old one stays. Returns whether the pictures posted.
    """
    pr, head = delivery.pr, delivery.head
    try:
        with tempfile.TemporaryDirectory(prefix="pr-shots-") as tmp:
            before = take(delivery.main_checkout, Path(tmp) / "before", runner)
            after = take(delivery.head_checkout, Path(tmp) / "after", runner)
        if not after:
            msg = "the head drew no pictures"
            raise RuntimeError(msg)
        comparison = compare(before, after)
        folder = folder_for(pr, head)
        for name in comparison.changed:
            for side, pictures in (("before", before), ("after", after)):
                if name in pictures:
                    host.put_file(
                        branch=BRANCH,
                        path=f"{folder}/{side}/{name}.svg",
                        content=pictures[name],
                        message=f"Pictures of {name} {side} PR #{pr} at {head[:12]}",
                    )
        host.add_issue_comment(pr, comment_body(host.repo, folder, head, comparison))
    except FAILURES as exc:
        reason = f"{type(exc).__name__}: {exc}"
        trace({"event": "pr_shots_failed", "pr": pr, "head": head, "reason": reason})
        try:
            host.add_issue_comment(pr, missing_body(head, reason))
        except FAILURES as again:
            trace({"event": "pr_shots_failed", "pr": pr, "head": head, "reason": f"comment: {again}"})
        return False
    trace({"event": "pr_shots_posted", "pr": pr, "head": head, "changed": list(comparison.changed)})
    return True


#: The paths a pull request changes, read from the forge.
ChangedFiles = Callable[[str], Sequence[str]]
#: The name main has in the delivery's checkout.
MAIN = "origin/main"


@dataclass(frozen=True)
class AfterDelivery:
    """Post the pictures once a delivery opened a pull request that changes the view (issue #1428).

    The delivery's own checkout lends two throwaway checkouts, one of main
    and one of the head, which are removed again; nothing here fails the
    delivery.
    """

    host: ShotsHost
    changed: ChangedFiles
    checkout: Path
    trace: Trace
    run: Runner

    def __call__(self, *, pr: str, head: str) -> None:
        """Post the pictures on ``pr`` at ``head`` when its change touches the view."""
        try:
            files = self.changed(pr)
        except FAILURES as exc:
            self.trace({"event": "pr_shots_failed", "pr": pr, "head": head, "reason": f"files: {exc}"})
            return
        if not wants_shots(files):
            return
        # Beside the delivery's checkout, not in /tmp: there each tree's fresh
        # environment copied every package, and the SDK's large wheel filled
        # the quota; on the cache's own disk uv links them (issue #1878).
        with tempfile.TemporaryDirectory(prefix="pr-shots-trees-", dir=self.checkout.parent) as tmp:
            main, tip = Path(tmp) / "main", Path(tmp) / "head"
            made: list[Path] = []
            try:
                for tree, ref in ((main, MAIN), (tip, head)):
                    self.run(["git", "worktree", "add", "--detach", str(tree), ref], self.checkout)
                    made.append(tree)
                post(self.host, Delivery(pr, head, main, tip), self.trace, self.run)
            except FAILURES as exc:
                reason = f"checkout: {exc}"
                self.trace({"event": "pr_shots_failed", "pr": pr, "head": head, "reason": reason})
            finally:
                for tree in made:
                    try:
                        self.run(["git", "worktree", "remove", "--force", str(tree)], self.checkout)
                    except FAILURES:
                        self.trace({"event": "pr_shots_tree_left", "pr": pr, "path": str(tree)})


def side_texts(checkout: Path, out: Path, runner: Runner) -> dict[str, str]:
    """The text of each screen as drawn by the code in ``checkout``, from the same fixed demo trace."""
    runner([*PYTHON, "-m", "dev_org.tui.shots", "--texts", str(out)], checkout)
    loaded = json.loads(out.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        msg = "the screens' text is not a mapping"
        raise TypeError(msg)
    return {str(name): str(text) for name, text in loaded.items()}


@dataclass(frozen=True)
class ScreenTexts:
    """Render every screen on main and on a PR's head, in a throwaway clone (issue #2332).

    The merge pass compares the two sides; a PR whose screens draw the same
    text needs no person's likeness check. Any failure raises, and the
    caller then keeps the PR held.
    """

    remote: str
    git: Callable[..., None]
    git_in: Callable[..., None]
    run: Runner

    def __call__(self, pr: str) -> dict[str, dict[str, str]]:
        """``{"main": {screen: text}, "head": {screen: text}}`` for pull request ``pr``.

        Every failure, a timed-out render included, is raised as a RuntimeError,
        which the merge pass reads as "not rendered" and keeps the hold.
        """
        try:
            return self._render(pr.removeprefix("#"))
        except FAILURES as error:
            msg = f"screens of PR #{pr} not rendered: {type(error).__name__}: {error}"
            raise RuntimeError(msg) from error

    def _render(self, number: str) -> dict[str, dict[str, str]]:
        with tempfile.TemporaryDirectory(prefix="dev-org-likeness-") as tmp:
            root = Path(tmp)
            clone = str(root / "repo")
            self.git("clone", "--no-checkout", self.remote, clone)
            self.git_in(clone, "fetch", "origin", "main", f"pull/{number}/head:likeness-head")
            sides: dict[str, dict[str, str]] = {}
            for side, ref in (("main", "origin/main"), ("head", "likeness-head")):
                tree = root / side
                self.git_in(clone, "worktree", "add", "--detach", str(tree), ref)
                sides[side] = side_texts(tree, root / f"{side}.json", self.run)
            return sides


class GitHubShotsHost:
    """Put a picture on the pictures branch through GitHub's contents API."""

    def __init__(self, api: Callable[..., object], repo: str, comment: Callable[[str, str], None]) -> None:
        """Bind GitHub's API call, the repository, and the comment writer."""
        self._api = api
        self.repo = repo
        self._comment = comment

    def _ensure_branch(self, branch: str) -> None:
        try:
            self._api("GET", f"/repos/{self.repo}/git/ref/heads/{branch}")
        except FAILURES:
            meta = self._api("GET", f"/repos/{self.repo}")
            default = str(meta.get("default_branch", "main")) if isinstance(meta, dict) else "main"
            ref = self._api("GET", f"/repos/{self.repo}/git/ref/heads/{default}")
            sha = ref["object"]["sha"] if isinstance(ref, dict) else ""
            body = {"ref": f"refs/heads/{branch}", "sha": sha}
            self._api("POST", f"/repos/{self.repo}/git/refs", body=body)

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        """Write one file on a branch through the contents API."""
        self._ensure_branch(branch)
        body = {"message": message, "content": base64.b64encode(content).decode(), "branch": branch}
        self._api("PUT", f"/repos/{self.repo}/contents/{path}", body=body)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on a pull request."""
        self._comment(external_id, body)


class GitHubShotsMixin:
    """Make the pictures step for this repository, mixed into ``GitHubAdapter``."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]: ...
        @staticmethod
        def _run_shell_in(folder: str, command: str) -> None: ...
        def add_issue_comment(self, external_id: str, body: str) -> None:
            """Write one comment on an issue or pull request."""

        def pr_file_changes(self, *, pr: str) -> list[dict[str, str]]:
            """Each changed file of a pull request."""

        def _authed_remote(self) -> str: ...
        @staticmethod
        def _run_git(*args: str) -> None: ...
        @staticmethod
        def _run_git_in(folder: str, *args: str) -> None: ...

    def screen_texts(self, *, pr: str) -> dict[str, dict[str, str]]:
        """The text of every screen on main and on ``pr``'s head, for the likeness gate (issue #2332)."""
        return ScreenTexts(self._authed_remote(), self._run_git, self._run_git_in, self._run_quoted)(pr)

    def after_delivery(self, checkout: Path, trace: Trace) -> AfterDelivery:
        """The step that posts the pictures after a delivery from ``checkout``."""
        host = GitHubShotsHost(self._api, self.repo, self.add_issue_comment)
        return AfterDelivery(host, self._pr_paths, checkout, trace, self._run_quoted)

    def _pr_paths(self, pr: str) -> list[str]:
        return [f["filename"] for f in self.pr_file_changes(pr=pr)]

    def _run_quoted(self, cmd: Sequence[str], cwd: Path) -> None:
        self._run_shell_in(str(cwd), shlex.join(cmd))
