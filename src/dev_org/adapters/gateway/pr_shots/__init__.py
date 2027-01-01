"""Before and after pictures of the view on a pull request (issue #1416).

When a delivery's pull request changes the terminal view, the pictures of
every screen from main (before) and from the pull request's head (after)
are pushed to a branch of their own, ``pr-shots``, and the "Before and after"
section of the pull request's own description shows one composed picture per
changed screen (issues #5713, #5727). ``gh`` cannot attach an image, but the
repository is public, so a picture on a branch is linked by its raw address.

Taking pictures never fails the delivery: a failure is written to the trace
and the description's section says the pictures are missing.
"""

from __future__ import annotations

import base64
import json
import shlex
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.adapters.gateway.pr_shots import compose, demos
from dev_org.adapters.gateway.pr_shots import screens as screens_mod
from dev_org.adapters.gateway.pr_shots.base import git_line, merge_base
from dev_org.adapters.gateway.pr_shots.text import (
    BRANCH,
    COMPOSED,
    Comparison,
    framed,
    missing_body,
    pictures_body,
    raw_url,
    with_section,
)

#: A pull request that changes a file under this folder gets pictures.
VIEW_FOLDER = "src/dev_org/entries/tui/"

#: What taking or posting pictures may raise; none of it fails the delivery.
FAILURES = (OSError, subprocess.SubprocessError, RuntimeError, ValueError, KeyError, TypeError)

#: The Python the pictures are drawn with, in a checkout of main or of a head.
#: Every optional dependency is installed, because importing ``dev_org.state``
#: needs the database driver; without it main drew nothing (issue #1844).
PYTHON = ("uv", "run", "--all-extras", "python")

Runner = Callable[[Sequence[str], Path], None]
Trace = Callable[[dict[str, object]], None]


class ShotsHost(Protocol):
    """What the pictures need from the forge: a file on a branch and the pull request's description."""

    repo: str

    def put_file(self, *, branch: str, path: str, content: bytes, message: str) -> None:
        """Write one file on a branch, making the branch when it is missing."""
        ...

    def pr_body(self, pr: str) -> str:
        """The pull request's description."""
        ...

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace the pull request's description."""
        ...


def wants_shots(files: Sequence[str]) -> bool:
    """Whether a pull request changing these files changes the view."""
    return any(f.startswith(VIEW_FOLDER) for f in files)


def take(checkout: Path, out: Path, runner: Runner) -> dict[str, bytes]:
    """The pictures of each screen as drawn by the code in ``checkout``.

    The runner runs one command in a folder and raises when it fails; the
    caller gives it, so this module never starts a process of its own.
    """
    runner([*PYTHON, "-m", "dev_org.entries.tui.shots", str(out)], checkout)
    return {p.stem: p.read_bytes() for p in sorted(out.glob("*.svg"))}


def compare(names: Sequence[str], composed: Mapping[str, bytes]) -> Comparison:
    """Sort the screens into changed and unchanged: changed when their text differs (issue #5713)."""
    return Comparison(tuple(composed), tuple(n for n in names if n not in composed))


def folder_for(pr: str, head: str) -> str:
    """The folder on the pictures branch for one head of one pull request."""
    return f"pr-{pr.removeprefix('#')}/{head[:12]}"


@dataclass(frozen=True)
class Delivery:
    """One head of one pull request, and the checkouts of main and of that head."""

    pr: str
    head: str
    main_checkout: Path
    head_checkout: Path


def post(host: ShotsHost, delivery: Delivery, trace: Trace, runner: Runner) -> bool:
    """Push the pictures and show them in the pull request's description; never raise.

    Each head gets a folder of its own on the pictures branch, and the
    description's "Before and after" section is rewritten for the newest
    head (issue #5727). Returns whether the pictures posted.
    """
    pr, head = delivery.pr, delivery.head
    try:
        comparison = _push_pictures(host, delivery, runner)
        describe(host, pr, pictures_body(host.repo, folder_for(pr, head), head, comparison))
    except FAILURES as exc:
        reason = f"{type(exc).__name__}: {exc}"
        trace({"event": "pr_shots_failed", "pr": pr, "head": head, "reason": reason})
        try:
            describe(host, pr, missing_body(head, reason))
        except FAILURES as again:
            trace({"event": "pr_shots_failed", "pr": pr, "head": head, "reason": f"description: {again}"})
        return False
    trace({"event": "pr_shots_posted", "pr": pr, "head": head, "changed": list(comparison.changed)})
    return True


def describe(host: ShotsHost, pr: str, text: str) -> None:
    """Rewrite the "Before and after" section of ``pr``'s description with ``text``, leaving the rest."""
    number = pr.removeprefix("#")
    host.edit_pr_body(pr=number, body=with_section(host.pr_body(number), framed(text)))


def _push_pictures(host: ShotsHost, delivery: Delivery, runner: Runner) -> Comparison:
    """Draw every screen on both sides and push the changed ones' pictures to the head's folder."""
    with tempfile.TemporaryDirectory(prefix="pr-shots-") as tmp:
        before, _ = demos.split(take(delivery.main_checkout, Path(tmp) / "before", runner))
        after, demo = demos.split(take(delivery.head_checkout, Path(tmp) / "after", runner))
    if not after:
        msg = "the head drew no pictures"
        raise RuntimeError(msg)
    changed = compose.composed(before, after)
    comparison = demos.beside(compare(list(dict.fromkeys([*before, *after])), changed), demo)
    folder = folder_for(delivery.pr, delivery.head)
    for side, pictures in (("before", before), ("after", after), ("demo", demo), (COMPOSED, changed)):
        shown = {name: pictures[name] for name in comparison.changed if name in pictures}
        _push(host, delivery, f"{folder}/{side}", shown)
    return comparison


def _push(host: ShotsHost, delivery: Delivery, folder: str, pictures: Mapping[str, bytes]) -> None:
    """Put each picture in ``folder`` on the pictures branch."""
    side = folder.rsplit("/", 1)[-1]
    for name, content in pictures.items():
        host.put_file(
            branch=BRANCH,
            path=f"{folder}/{name}.svg",
            content=content,
            message=f"Pictures of {name} {side} PR #{delivery.pr} at {delivery.head[:12]}",
        )


#: The paths a pull request changes, read from the forge.
ChangedFiles = Callable[[str], Sequence[str]]
#: The name main has in the delivery's checkout.
MAIN = "origin/main"


@dataclass(frozen=True)
class AfterDelivery:
    """Post the pictures once a delivery opened a pull request that changes the view (issue #1428).

    The delivery's own checkout lends two throwaway checkouts, one of main
    and one of the head, which are removed again; nothing here fails the
    delivery. Either way the pictures go in the pull request's description:
    the project's listed screens (issue #5718), or else the view's (issue #5727).
    """

    host: ShotsHost
    changed: ChangedFiles
    checkout: Path
    trace: Trace
    run: Runner
    screens: tuple[screens_mod.Screen, ...] = ()

    def __call__(self, *, pr: str, head: str) -> None:
        """Post the pictures on ``pr`` at ``head`` when its change touches the view or a listed screen."""
        try:
            files = self.changed(pr)
        except FAILURES as exc:
            self.trace({"event": "pr_shots_failed", "pr": pr, "head": head, "reason": f"files: {exc}"})
            return
        listed = screens_mod.touched(self.screens, files)
        if listed or (not self.screens and wants_shots(files)):
            self._in_trees(pr, head, lambda main, tip: self._post(Delivery(pr, head, main, tip), listed))

    def _post(self, delivery: Delivery, listed: Sequence[screens_mod.Screen]) -> None:
        if not listed:
            post(self.host, delivery, self.trace, self.run)
            return
        pr, head = delivery.pr, delivery.head
        sides = screens_mod.Sides(pr, head, delivery.main_checkout, delivery.head_checkout)
        try:
            shown = screens_mod.place(self.host, sides, listed, self.run, folder_for(pr, head))
        except FAILURES as exc:
            reason = f"{type(exc).__name__}: {exc}"
            self.trace({"event": "pr_shots_failed", "pr": pr, "head": head, "reason": reason})
            return
        self.trace({"event": "pr_shots_posted", "pr": pr, "head": head, "changed": shown})

    def _in_trees(self, pr: str, head: str, work: Callable[[Path, Path], None]) -> None:
        """Run ``work`` with throwaway checkouts of main and of ``head``, removed again after."""
        # Beside the delivery's checkout, not in /tmp: there each tree's fresh
        # environment copied every package, and the SDK's large wheel filled
        # the quota; on the cache's own disk uv links them (issue #1878).
        with tempfile.TemporaryDirectory(prefix="pr-shots-trees-", dir=self.checkout.parent) as tmp:
            main, tip = Path(tmp) / "main", Path(tmp) / "head"
            made: list[Path] = []
            try:
                base = merge_base(self.checkout, (MAIN, head), Path(tmp) / "base.txt", self.run)
                for tree, ref in ((main, base), (tip, head)):
                    self.run(["git", "worktree", "add", "--detach", str(tree), ref], self.checkout)
                    made.append(tree)
                work(main, tip)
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
    runner([*PYTHON, "-m", "dev_org.entries.tui.shots", "--texts", str(out)], checkout)
    loaded = json.loads(out.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        msg = "the screens' text is not a mapping"
        raise TypeError(msg)
    return {str(name): str(text) for name, text in loaded.items()}


@dataclass(frozen=True)
class ScreenTexts:
    """Render every screen on main and on a PR's head, in a throwaway clone (issue #2332).

    The merge pass compares the two sides; a PR whose screens draw the same
    text needs no person's likeness check. The Stats and Upkeep tabs and each
    Stats chart are among them, drawn on recorded numbers (issue #6474). Any
    failure raises, and the caller then keeps the PR held.
    """

    remote: str
    git: Callable[..., None]
    git_in: Callable[..., None]
    run: Runner
    #: Where the composed pictures of the changed screens go; without one only text is compared.
    host: ShotsHost | None = None

    def __call__(self, pr: str) -> dict[str, dict[str, str]]:
        """``{"main": {screen: text}, "head": {screen: text}, "base": {...}, "pictures": {...}}`` for ``pr``.

        "main" is drawn at the merge base of the head and main (issue #5714),
        named in ``base["commit"]``; ``pictures`` links each changed screen's
        composed picture by its name without a width. Every failure, a
        timed-out render included, is raised as a RuntimeError, which the
        merge pass reads as "not rendered" and keeps the hold.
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
            base = merge_base(Path(clone), (MAIN, "likeness-head"), root / "base.txt", self.run)
            head = git_line(Path(clone), ("rev-parse", "likeness-head"), root / "head.txt", self.run)
            sides: dict[str, dict[str, str]] = {"base": {"commit": base}}
            trees = {}
            for side, ref in (("main", base), ("head", "likeness-head")):
                trees[side] = root / side
                self.git_in(clone, "worktree", "add", "--detach", str(trees[side]), ref)
                sides[side] = side_texts(trees[side], root / f"{side}.json", self.run)
            if sides["main"] != sides["head"]:
                sides["pictures"] = self._pictures(Delivery(number, head, trees["main"], trees["head"]), root)
            return sides

    def _pictures(self, delivery: Delivery, root: Path) -> dict[str, str]:
        """Push each changed screen's composed picture and return its address; none when they fail."""
        if self.host is None:
            return {}
        try:
            before, _ = demos.split(take(delivery.main_checkout, root / "before-svg", self.run))
            after, _ = demos.split(take(delivery.head_checkout, root / "after-svg", self.run))
            changed = compose.composed(before, after)
            folder = f"likeness-{folder_for(delivery.pr, delivery.head)}/{COMPOSED}"
            _push(self.host, delivery, folder, changed)
        except FAILURES:
            return {}
        return {name: raw_url(self.host.repo, f"{folder}/{name}.svg") for name in changed}


class GitHubShotsHost:
    """Put a picture on the pictures branch through GitHub's contents API."""

    def __init__(self, api: Callable[..., object], repo: str) -> None:
        """Bind GitHub's API call and the repository."""
        self._api = api
        self.repo = repo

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

    def pr_body(self, pr: str) -> str:
        """The pull request's description, or empty when it has none."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        return str(data.get("body") or "") if isinstance(data, dict) else ""

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace the pull request's description."""
        self._api("PATCH", f"/repos/{self.repo}/pulls/{pr}", body={"body": body})


class GitHubShotsMixin:
    """Make the pictures step for this repository, mixed into ``GitHubAdapter``."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]: ...
        @staticmethod
        def _run_shell_in(folder: str, command: str) -> None: ...
        def pr_file_changes(self, *, pr: str) -> list[dict[str, str]]:
            """Each changed file of a pull request."""

        def _authed_remote(self) -> str: ...
        @staticmethod
        def _run_git(*args: str) -> None: ...
        @staticmethod
        def _run_git_in(folder: str, *args: str) -> None: ...

    def screen_texts(self, *, pr: str) -> dict[str, dict[str, str]]:
        """The text of every screen on main and on ``pr``'s head, for the likeness gate (issue #2332)."""
        host = GitHubShotsHost(self._api, self.repo)
        return ScreenTexts(self._authed_remote(), self._run_git, self._run_git_in, self._run_quoted, host)(pr)

    def after_delivery(
        self, checkout: Path, trace: Trace, *, screens: Sequence[Mapping[str, object]] = ()
    ) -> AfterDelivery:
        """The step that posts the pictures after a delivery from ``checkout``.

        ``screens`` is the project's list of screens from the settings (issue #5718).
        """
        host = GitHubShotsHost(self._api, self.repo)
        listed = screens_mod.parse(screens)
        return AfterDelivery(host, self._pr_paths, checkout, trace, self._run_quoted, listed)

    def _pr_paths(self, pr: str) -> list[str]:
        return [f["filename"] for f in self.pr_file_changes(pr=pr)]

    def _run_quoted(self, cmd: Sequence[str], cwd: Path) -> None:
        self._run_shell_in(str(cwd), shlex.join(cmd))
