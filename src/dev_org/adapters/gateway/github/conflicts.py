"""The GitHub adapter's conflict actions (issue #1578, slice G2 of epic #1026).

Reading why a pull request conflicts, regenerating the script-written files
from main, and closing a pull request whose code main removed.
``GitHubAdapter`` mixes this class in; callers keep importing the adapter
from ``dev_org.adapters.gateway.github``.
"""

from __future__ import annotations

import contextlib
import tempfile
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github.client import JSON, MendSide, rebase_taking_main
from dev_org.adapters.gateway.github.pulls import GitHubPullsMixin
from dev_org.adapters.gateway.github.shapes import (
    base_ref,
    compared_files,
    head_sha,
    is_dirty,
    merge_base,
    tree_files,
)
from dev_org.model.names.branches import GENERATED_FILES, KEYWISE_MERGED_FILES, MEND_TITLE_MARK

#: The subject of the commit a conflict repair pushes after regenerating the
#: machine-written files from main (t-GH-868 AC1). The commit keeps the type
#: and a distinct, imperative subject so the branch's own message table and
#: `dev-org check` accept it; the body states why, for whoever reads the log.
_REGENERATE_COMMIT = "fix: Rewrite the script-generated files from main after a conflict"

#: How much of a failed repair's error the trace keeps: its last characters,
#: where git and a script put the cause (issue #4356).
_REASON_TAIL = 300


class GitHubConflictsMixin(GitHubPullsMixin):
    """Merge-conflict resolution on pull requests, mixed into ``GitHubAdapter``."""

    if TYPE_CHECKING:

        def add_issue_comment(self, external_id: str, body: str) -> None:
            """Comment on an issue or pull request; the adapter's board half carries it."""

        def read_issue(self, external_id: str) -> dict[str, object]:
            """Read one issue; the adapter's board half carries it."""

    # -- merge-conflict resolution (t-GH-868) -------------------------------

    def pr_conflict(self, *, pr: str) -> dict[str, object] | None:
        """Report the conflicted paths of a dirty PR, split into three views.

        The ``conflicting`` view is every path of the PR's own diff -- the files
        a rebase would replay against main -- which is where a conflict can
        arise; ``generated`` is the subset a script generates and ``removed``
        the subset main no longer carries, so the core's classifier can decide
        the repair (ADR-DEV-011). A PR that is not conflicted (not dirty), or
        whose diff cannot be read, returns None: there is nothing to repair.
        """
        pr_num = str(pr)
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr_num}")
        if not is_dirty(data):
            return None
        paths = self._conflict_candidates(data, pr_num)
        if not paths:
            return None
        main_files = self._main_file_names()
        removed = tuple(path for path in paths if path not in main_files)
        generated = tuple(path for path in paths if path in self._generated_files())
        return {
            "conflicting": tuple(paths),
            "generated": generated,
            "removed": removed,
        }

    def _conflict_candidates(self, data: JSON, pr: str) -> list[str]:
        """The PR's paths where a conflict can arise; empty when the diff cannot be read.

        A conflict can arise only in a file both sides changed since they
        parted; narrowing to those keeps a code PR whose one clash is in a
        generated file repairable. An unreadable comparison keeps every path.
        """
        try:
            paths = self.pr_files(pr=pr)
        except Exception:  # noqa: BLE001 - an unreadable diff is no conflicted paths
            return []
        both = self._changed_on_main_since(data) if paths else None
        if both is None:
            return paths
        return [path for path in paths if path in both]

    def _changed_on_main_since(self, data: JSON) -> frozenset[str] | None:
        """The paths main changed since the PR's branch parted from it.

        Read from GitHub's compare view (merge base to main), so no clone is
        needed per pass. None when the comparison cannot be read or is too
        large to list in full, and the caller then keeps every path.
        """
        head = head_sha(data)
        base = base_ref(data)
        if not head:
            return None
        try:
            parted = self._api("GET", f"/repos/{self.repo}/compare/{base}...{head}")
            parted_at = merge_base(parted)
            if not parted_at:
                return None
            moved = self._api("GET", f"/repos/{self.repo}/compare/{parted_at}...{base}")
        except Exception:  # noqa: BLE001 - an unreadable comparison keeps every path
            return None
        return compared_files(moved)

    def _generated_files(self) -> frozenset[str]:
        """The scene's generated-file registry, so the gateway is not its own judge.

        The core owns which files a script generates (``GENERATED_FILES``); the
        gateway reads that decision, never a copy, so the two cannot drift. A
        file a script generates is machine-owned and its conflict is repaired by
        running the script again.
        """
        return frozenset(GENERATED_FILES)

    def _main_file_names(self) -> frozenset[str]:
        """Every path on main's current tree, from the git tree API.

        Whether a conflicted file is code main removed or renamed is decided by
        whether it still exists on main. A tree that cannot be read names no
        files, so ``removed`` reads empty and the classifier falls back to the
        other views rather than guessing about removed code.
        """
        try:
            base = self._base_sha("main")
        except Exception:  # noqa: BLE001 - an unreadable main means no file facts
            return frozenset()
        try:
            tree = self._api("GET", f"/repos/{self.repo}/git/trees/{base}?recursive=1")
        except Exception:  # noqa: BLE001 - an unreadable tree means no file facts
            return frozenset()
        return tree_files(tree)

    def close_removed_code_pr(
        self, *, pr: str, branch: str, head_sha: str, issue: str, removed: tuple[str, ...]
    ) -> str:
        """Preserve the head, comment on the removed code, close the PR and release the issue.

        The contract of AC3 of t-GH-868: a PR whose conflict touches code main
        removed or renamed cannot be saved by any hand resolution, so its head is
        preserved under a ``partial/<issue>/<moment>`` tag, the PR is closed
        with a comment naming the removed code, and the issue becomes eligible
        again so the next delivery starts from main. This reuses the partial-release
        path (tag + close + branch removal) and writes the one comment naming the
        removed code in front of it. Returns the tag name.
        """
        if removed:
            body = (
                "dev-org closed this pull request because its change conflicts "
                f"with code main has removed or renamed: {', '.join(removed)}. "
                f"The work is preserved as a tag and issue #{issue} will be "
                "delivered again from main."
            )
            # A comment that cannot be written is one lost part; the release below
            # is what makes the issue deliverable again, so it still runs.
            with contextlib.suppress(Exception):
                self.add_issue_comment(pr, body)
        return self.release_partial_pr(pr=pr, branch=branch, head_sha=head_sha, issue=issue)

    def regenerate_conflict_pr(
        self, *, pr: str, branch: str, paths: tuple[str, ...], commands: tuple[str, ...]
    ) -> list[str]:
        """Take main's version of the generated paths, rerun their scripts, push.

        The contract of AC1 of t-GH-868: a conflict that is only in files a
        script generates is repaired by resetting those files to main's content
        and running the producing script again, so the branch's content is the
        machine's, taken from main, never a hand resolution. The work runs in a
        temporary clone of the repository so it never touches the shared checkout;
        the regenerated paths are pushed to origin and returned for the trace. A
        step that cannot complete raises, and the caller records and passes the
        repair over rather than force-resolving hand-written code.
        """
        del pr  # the branch names the PR; the repair pushes to that branch
        with tempfile.TemporaryDirectory(prefix="dev-org-regenerate-") as folder:
            self._clone_branch(folder, branch)
            # A conflict that is only in generated files is repaired by
            # rebasing onto main, taking main's version of each generated file
            # wherever a step stops, and letting the script regenerate it: the
            # branch's read of those files becomes the machine's, never a hand
            # resolution (t-GH-868 AC1). A stop in any other file aborts.
            rebase_taking_main(folder, frozenset(paths))
            self._prepare_scripts(folder, needed=bool(commands))
            for command in commands:
                self._run_shell_in(folder, command)
            if self._git_dirty_in(folder):
                self._run_git_in(folder, "add", "-A")
                self._run_git_in(folder, "commit", "-m", _REGENERATE_COMMIT)
            self._run_git_in(folder, "push", "--force-with-lease", "origin", branch)
        return list(paths)

    def resolve_conflict(self, *, pr: str) -> bool:
        """Repair PR ``pr``'s conflict when no file needs judgement; False when it cannot.

        The conflict step of the merge pass (issue #1397) asks for this by name.
        It rebases the branch onto main in a temporary clone, joining a clash in
        a key-wise merged file (``.test_durations``, issue #3639) and taking
        main's side of a generated file, whose script then runs again. A stop in
        a hand-written file, or a merged file that is not valid JSON, aborts the
        rebase, nothing is pushed, and the PR goes back to its engine as before,
        unless only a mend changed that file on main: then the hunks keep main's
        side, and ``mend_sides_kept`` names them for the trace (issue #4243).
        A repair that gives up on an error keeps the step and the error's tail
        for ``conflict_repair_failure`` (issue #4356).
        """
        self._repair_failed: dict[str, dict[str, str]] = {}
        found = next((p for p in self.list_open_prs() if str(p.get("number")) == str(pr)), None)
        branch = str((found or {}).get("branch") or "")
        if not branch:
            return False
        mend = MendSide(is_mend=self._is_mend_issue)
        steps: list[str] = []
        try:
            self._rebase_and_push(branch, mend, steps)
        except (RuntimeError, OSError) as error:
            failed = steps[-1] if steps else "clone"
            self._repair_failed = {str(pr): {"step": failed, "reason": str(error)[-_REASON_TAIL:]}}
            return False
        self._mend_kept = {str(pr): tuple(mend.kept)}
        return True

    def conflict_repair_failure(self, *, pr: str) -> dict[str, str] | None:
        """The step and error tail of the last repair of PR ``pr`` that gave up (issue #4356)."""
        failed: dict[str, dict[str, str]] = getattr(self, "_repair_failed", {})
        return failed.get(str(pr))

    def mend_sides_kept(self, *, pr: str) -> tuple[str, ...]:
        """The hunks the last resolve of PR ``pr`` took from a mend on main (issue #4243)."""
        kept: dict[str, tuple[str, ...]] = getattr(self, "_mend_kept", {})
        return kept.get(str(pr), ())

    def _is_mend_issue(self, number: str) -> bool:
        """True when issue ``number`` is a mend's "Main is red" issue; False when it cannot be read."""
        try:
            title = str(self.read_issue(number).get("title") or "")
        except RuntimeError, OSError:
            return False
        return title.startswith(MEND_TITLE_MARK)

    def _rebase_and_push(
        self, branch: str, mend: MendSide | None = None, steps: list[str] | None = None
    ) -> None:
        """Rebase ``branch`` onto main in a temporary clone, repairing what needs no judgement, and push.

        Each step's name is appended to ``steps`` as it starts, so the last one
        names the step that failed when this raises (issue #4356).
        """
        steps = [] if steps is None else steps
        with tempfile.TemporaryDirectory(prefix="dev-org-resolve-") as folder:
            steps.append("clone")
            self._clone_branch(folder, branch)
            steps.append("rebase")
            taken = rebase_taking_main(
                folder, self._generated_files(), merged=KEYWISE_MERGED_FILES, mend=mend
            )
            regenerate = tuple(dict.fromkeys(GENERATED_FILES[path] for path in sorted(taken)))
            steps.append("install")
            self._prepare_scripts(folder, needed=bool(regenerate))
            for command in regenerate:
                steps.append(f"regenerate: {command}")
                self._run_shell_in(folder, command)
            steps.append("commit")
            if self._git_dirty_in(folder):
                self._run_git_in(folder, "add", "-A")
                self._run_git_in(folder, "commit", "-m", _REGENERATE_COMMIT)
            steps.append("push")
            self._run_git_in(folder, "push", "--force-with-lease", "origin", branch)

    def _prepare_scripts(self, folder: str, *, needed: bool) -> None:
        """Install the clone's packages, extras included, before a generating script runs.

        A fresh clone has no environment. ``uv run`` alone builds one without
        the extras, so a script that imports the database driver fails, and the
        repair gave up without a word (PR #4299, issue #4205).
        """
        if needed:
            self._run_shell_in(folder, "uv sync --all-extras --quiet")

    def _clone_branch(self, folder: str, branch: str) -> None:
        """Clone the repository into ``folder`` with ``branch`` checked out, committing as dev-org.

        The rebase writes commits, so the clone carries dev-org's own identity
        rather than whatever the host's git settings hold; a host with none
        made every repair fail (issue #3639).
        """
        self._run_git("clone", "--no-checkout", self._authed_remote(), folder)
        self._run_git_in(folder, "config", "user.name", "dev-org")
        self._run_git_in(folder, "config", "user.email", "dev-org@localhost")
        self._run_git_in(folder, "fetch", "origin", branch)
        self._run_git_in(folder, "checkout", "-b", branch, f"origin/{branch}")

    # -- helpers ------------------------------------------------------------
