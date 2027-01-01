"""The GitHub seam (GEN-R44): pull requests, checks and the remote as files.

``DEVORG_GITHUB_DIR`` names a folder holding the project's remote and its
pull requests: ``remote.git``, a bare repository that is the project's
remote, so pushes and merges land there; ``pulls/<n>.json`` for each pull
request, as ``gh pr view <n> --json number,title,body,headRefName,isDraft,
labels,state,comments,statusCheckRollup`` prints it, checks included; and
``writes.jsonl``, one line of JSON for each write, as for the board folder.

The adapter never calls the GitHub API: a test stands the folder in for
the hub, and the story's pull requests and checks are kept exactly this
way (story.md, "How the story is used as a fixture"). It speaks the
adapter contracts the delivery and the merge need, so the core cannot
tell the folder from the hub — that is the point of the seam.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import tempfile
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.clock import Clock
from dev_org.model.contracts.adapter_contracts import seam_names
from dev_org.model.names import branches

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: The setting that names the GitHub folder (GEN-R44).
GITHUB_DIR_ENV = seam_names.GITHUB_DIR_ENV

#: The bare repository that is the project's remote (GEN-R44).
REMOTE_DIRNAME = "remote.git"

#: The folder holding one ``pulls/<n>.json`` per pull request (GEN-R44).
PULLS_DIRNAME = "pulls"

#: The record of every write dev-org makes to the GitHub folder (GEN-R44).
WRITES_FILENAME = "writes.jsonl"

#: The file that may declare protected paths and required checks.
PROTECTION_FILENAME = "protection.json"

#: The pull request states the folder holds.
STATE_OPEN = "OPEN"
STATE_MERGED = "MERGED"


class GitHubDirError(RuntimeError):
    """The GitHub folder cannot be read or does not hold the GEN-R44 shape."""


class GitHubDirAdapter:
    """GitHub as a folder: pushes and merges land in ``remote.git``."""

    def __init__(self, directory: str | pathlib.Path, clock: Clock | None = None) -> None:
        """Bind the adapter to the folder named by ``DEVORG_GITHUB_DIR``."""
        self.directory = pathlib.Path(directory)
        self.clock = clock if clock is not None else Clock()

    @property
    def remote_path(self) -> pathlib.Path:
        """The bare repository that is the project's remote."""
        return self.directory / REMOTE_DIRNAME

    @property
    def pulls_dir(self) -> pathlib.Path:
        """The folder holding one ``pulls/<n>.json`` per pull request."""
        return self.directory / PULLS_DIRNAME

    @property
    def writes_path(self) -> pathlib.Path:
        """The file one line is appended to for each write."""
        return self.directory / WRITES_FILENAME

    # -- the remote ----------------------------------------------------------

    def push(self, workspace: pathlib.Path, branch: str) -> str:
        """Push one branch from the working copy to ``remote.git``; its head."""
        done = _git(["push", str(self.remote_path), f"{branch}:{branch}"], cwd=workspace)
        if done.returncode != 0:
            msg = f"the push to the bare remote failed: {done.stderr.strip()[-200:]}"
            raise GitHubDirError(msg)
        head = _git(["rev-parse", branch], cwd=workspace)
        if head.returncode != 0:
            msg = f"the pushed branch has no head: {branch}"
            raise GitHubDirError(msg)
        return head.stdout.strip()

    def main_head_sha(self) -> str:
        """The current head of the remote's main branch."""
        done = _git(["--git-dir", str(self.remote_path), "rev-parse", "main"], cwd=None)
        if done.returncode != 0:
            msg = "the bare remote holds no main branch"
            raise GitHubDirError(msg)
        return done.stdout.strip()

    def delete_remote_branch(self, branch: str) -> str | None:
        """Remove one branch from the bare remote, keeping its head first (t-GH-873).

        The branch's head is read and held under a ``replaced/`` tag in the
        remote before the branch is removed, and an unreadable or unwritable
        keep is a refusal, not a silent delete: no branch dev-org removes is
        lost for good. Returns the tag that kept the head, or None when the
        branch is already gone. Only a branch dev-org made is removed.
        """
        kept = self._keep_head(branch)
        done = _git(["--git-dir", str(self.remote_path), "branch", "-D", branch], cwd=None)
        if done.returncode != 0:
            msg = f"the branch cannot be removed from the remote: {branch}"
            raise GitHubDirError(msg)
        return kept

    def _keep_head(self, branch: str) -> str | None:
        """Keep a branch's head under a ``replaced/`` tag, or None when it is gone.

        The head is read from the bare remote and held as a lightweight tag
        behind the branch, before any destroy; a branch already gone keeps
        nothing. A keep that cannot be written raises, so the caller refuses
        to remove the branch.
        """
        sha = self._remote_rev(branch)
        if sha is None:
            return None
        tag = branches.keep_tag(branches.REPLACED_PREFIX, branch)
        made = _git(["--git-dir", str(self.remote_path), "tag", tag, sha], cwd=None)
        if made.returncode != 0:
            msg = f"the branch's head cannot be kept under a tag before removal: {branch}"
            raise GitHubDirError(msg)
        return tag

    def _remote_rev(self, branch: str) -> str | None:
        """The head sha of a branch in the bare remote, or None when it is absent."""
        done = _git(
            ["--git-dir", str(self.remote_path), "rev-parse", "--verify", f"refs/heads/{branch}"],
            cwd=None,
        )
        if done.returncode != 0:
            return None
        value = done.stdout.strip()
        return value or None

    # -- the pull requests ---------------------------------------------------

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: Sequence[str]) -> str:
        """Open one pull request: write ``pulls/<n>.json`` and log the write."""
        number = self._next_pr_number()
        record = {
            "number": number,
            "title": title,
            "body": body,
            "headRefName": branch,
            "isDraft": bool(draft),
            "labels": list(labels),
            "state": STATE_OPEN,
            "comments": [],
            "statusCheckRollup": [],
        }
        path = self.pulls_dir / f"{number}.json"
        self._dump_json(path, record)
        self._append_write("pr_open", number, {"branch": branch, "draft": bool(draft)})
        return str(number)

    def find_pr(self, *, branch: str) -> str | None:
        """The number of the open pull request for a branch, or None."""
        for number, record in self._all_prs().items():
            if record.get("headRefName") == branch and record.get("state") == STATE_OPEN:
                return str(number)
        return None

    def read_pr(self, number: str) -> dict[str, object]:
        """One pull request file as ``gh pr view`` prints it."""
        path = self.pulls_dir / f"{number}.json"
        if not path.is_file():
            msg = f"the GitHub folder holds no pull request {number}"
            raise GitHubDirError(msg)
        return self._load_json(path)

    def read_checks(self, number: str) -> list[dict[str, object]]:
        """The pull request's checks, from its ``statusCheckRollup``."""
        rollup = self.read_pr(number).get("statusCheckRollup")
        return [check for check in rollup if isinstance(check, dict)] if isinstance(rollup, list) else []

    def pr_merged(self, number: str) -> bool:
        """Whether the pull request has merged."""
        return self.read_pr(number).get("state") == STATE_MERGED

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        """The merge commit of a merged pull request, or None when it has not merged."""
        record = self.read_pr(pr)
        if record.get("state") != STATE_MERGED:
            return None
        return {"merged": True, "merge_commit": str(record.get("merge_commit") or "")}

    def pr_files(self, number: str) -> list[str]:
        """The paths the pull request's branch changes over the remote's main."""
        record = self.read_pr(number)
        branch = str(record.get("headRefName") or "")
        if not branch:
            return []
        with tempfile.TemporaryDirectory(prefix="dev-org-prfiles-") as clone_dir:
            clone = pathlib.Path(clone_dir) / "work"
            if _git(["clone", str(self.remote_path), str(clone)], cwd=None).returncode != 0:
                return []
            done = _git(["diff", "--name-only", f"origin/main...origin/{branch}"], cwd=clone)
            if done.returncode != 0:
                return []
            return [line.strip() for line in done.stdout.splitlines() if line.strip()]

    def branch_protection(self) -> dict[str, object]:
        """The protected paths and required checks, from ``protection.json``."""
        path = self.directory / PROTECTION_FILENAME
        if not path.is_file():
            return {"required_checks": [], "strict": False, "protected_paths": []}
        raw = self._load_json(path)
        return {
            "required_checks": _str_list(raw.get("required_checks")),
            "strict": bool(raw.get("strict", False)),
            "protected_paths": _str_list(raw.get("protected_paths")),
        }

    # -- the merge -----------------------------------------------------------

    def merge_pr(self, number: str) -> str:
        """Merge one pull request into the remote's main by rebase.

        The PR branch is rebased onto the remote's main when main has
        moved, main is fast-forwarded to the rebased branch, and the
        remote's main is pushed — the merge lands in ``remote.git`` and
        its newest commit is the last rebased commit (OD-GIT-1). The pull
        request is marked merged and the write is logged. Returns the
        merge commit's sha.
        """
        record = self.read_pr(number)
        branch = str(record.get("headRefName") or "")
        if not branch:
            msg = f"the pull request {number} names no branch"
            raise GitHubDirError(msg)
        with tempfile.TemporaryDirectory(prefix="dev-org-merge-") as clone_dir:
            clone = pathlib.Path(clone_dir) / "work"
            cloned = _git(["clone", str(self.remote_path), str(clone)], cwd=None)
            if cloned.returncode != 0:
                msg = f"the bare remote cannot be cloned for the merge: {cloned.stderr.strip()[-200:]}"
                raise GitHubDirError(msg)
            _git(["fetch", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"], cwd=clone)
            # The clone has no identity of its own; a rebase that rewrites
            # commits needs one, so the merge carries dev-org's mark.
            ident = ["-c", "user.name=dev-org", "-c", "user.email=dev-org@example.com"]
            rebased = _git([*ident, "rebase", "origin/main", f"origin/{branch}"], cwd=clone)
            if rebased.returncode != 0:
                _git(["rebase", "--abort"], cwd=clone)
                msg = f"the merge conflicts with the main branch: {branch}"
                raise GitHubDirError(msg)
            _git(["checkout", "main"], cwd=clone)
            _git(["reset", "--hard", "origin/main"], cwd=clone)
            merged = _git([*ident, "merge", "--ff-only", f"origin/{branch}"], cwd=clone)
            if merged.returncode != 0:
                msg = f"main cannot take the branch by fast-forward: {branch}"
                raise GitHubDirError(msg)
            pushed = _git(["push", "origin", "main"], cwd=clone)
            if pushed.returncode != 0:
                msg = f"the merged main cannot be pushed: {pushed.stderr.strip()[-200:]}"
                raise GitHubDirError(msg)
            head = _git(["rev-parse", "HEAD"], cwd=clone)
        merge_commit = head.stdout.strip()
        record["state"] = STATE_MERGED
        record["merge_commit"] = merge_commit
        self._dump_json(self.pulls_dir / f"{number}.json", record)
        self._append_write("pr_merge", int(number), {"branch": branch, "merge_commit": merge_commit})
        return merge_commit

    # -- the files -----------------------------------------------------------

    def _next_pr_number(self) -> int:
        """The next pull request number: one more than the highest held."""
        highest = 0
        for number in self._all_prs():
            if number.isdigit():
                highest = max(highest, int(number))
        return highest + 1

    def _all_prs(self) -> dict[str, dict[str, object]]:
        """Every pull request file, keyed by its number."""
        prs: dict[str, dict[str, object]] = {}
        if not self.pulls_dir.is_dir():
            return prs
        for path in sorted(self.pulls_dir.glob("*.json")):
            prs[path.stem] = self._load_json(path)
        return prs

    def _append_write(self, what: str, number: object, fields: dict[str, object]) -> None:
        """One line of JSON for each write dev-org makes to the folder."""
        line = {
            "at": self.clock.now().isoformat(),
            "write": what,
            "number": number,
            "fields": fields,
        }
        self.writes_path.parent.mkdir(parents=True, exist_ok=True)
        with self.writes_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=True, sort_keys=True) + "\n")

    @staticmethod
    def _load_json(path: pathlib.Path) -> dict[str, object]:
        """Read one JSON file as an object; a broken file is an error, not a gap."""
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            msg = f"the GitHub folder file cannot be read: {path}"
            raise GitHubDirError(msg) from None
        if not isinstance(parsed, dict):
            msg = f"the GitHub folder file is not an object: {path}"
            raise GitHubDirError(msg)
        return parsed

    @staticmethod
    def _dump_json(path: pathlib.Path, data: Mapping[str, object]) -> None:
        """Write one JSON file, readable, keys sorted."""
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True)
        path.write_text(text + "\n", encoding="utf-8")


def _str_list(value: object) -> list[str]:
    """A JSON list as a list of text; anything else is empty."""
    return [str(item) for item in value] if isinstance(value, list) else []


def _git_bin() -> str:
    """The git executable's absolute path (S607: no partial path)."""
    found = shutil.which("git")
    if not found:
        msg = "git is not installed"
        raise GitHubDirError(msg)
    return found


def _git(args: Sequence[str], *, cwd: pathlib.Path | None) -> subprocess.CompletedProcess[str]:
    """Run git; the caller checks the result."""
    return subprocess.run(  # noqa: S603 - git with our own arguments
        [_git_bin(), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


__all__ = [
    "GITHUB_DIR_ENV",
    "PROTECTION_FILENAME",
    "REMOTE_DIRNAME",
    "STATE_MERGED",
    "STATE_OPEN",
    "WRITES_FILENAME",
    "GitHubDirAdapter",
    "GitHubDirError",
]
