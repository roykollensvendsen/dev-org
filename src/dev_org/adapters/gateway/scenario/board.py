"""The ``gh`` adapter behind ``dev-org scenario reset`` (issue #1347).

It offers the ``ScenarioBoard`` contract of ``dev_org.core.generation.scenarios.scenario`` for
one GitHub repository, through the ``gh`` command the operator is already
logged in with. It is meant for a throwaway test project only: reset closes
everything open there.
"""

from __future__ import annotations

import json
import shutil
import subprocess

from dev_org.model.names import branches

#: How long one ``gh`` call may take before reset gives up.
_TIMEOUT_S = 60


class GhScenarioBoard:
    """A test project's board and branches, read and changed through ``gh``."""

    def __init__(self, repo: str) -> None:
        """Bind the adapter to ``owner/name``; refuse when ``gh`` is missing."""
        found = shutil.which("gh")
        if not found:
            msg = "gh is not installed"
            raise RuntimeError(msg)
        self._gh = found
        self._repo = repo

    def _run(self, *args: str) -> str:
        """Run one ``gh`` call and return its output; raise with its error on failure."""
        done = subprocess.run(  # noqa: S603 - gh with our own arguments
            [self._gh, *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=_TIMEOUT_S,
        )
        if done.returncode != 0:
            msg = f"gh {' '.join(args[:2])} failed: {done.stderr.strip()}"
            raise RuntimeError(msg)
        return done.stdout

    def _numbers(self, kind: str) -> list[str]:
        """The numbers of the open issues or pull requests (``kind`` is ``issue`` or ``pr``)."""
        out = self._run(
            kind, "list", "-R", self._repo, "--state", "open", "--limit", "500", "--json", "number"
        )
        return [str(item["number"]) for item in json.loads(out or "[]")]

    def open_pull_requests(self) -> list[str]:
        """The numbers of the open pull requests."""
        return self._numbers("pr")

    def close_pull_request(self, number: str) -> None:
        """Close one pull request without merging it."""
        self._run("pr", "close", number, "-R", self._repo)

    def open_issues(self) -> list[str]:
        """The numbers of the open issues."""
        return self._numbers("issue")

    def close_issue(self, number: str) -> None:
        """Close one issue as not planned."""
        self._run("issue", "close", number, "-R", self._repo, "--reason", "not planned")

    def branches(self) -> list[str]:
        """The names of the remote branches."""
        out = self._run("api", "--paginate", f"repos/{self._repo}/branches", "--jq", ".[].name")
        return [line for line in out.splitlines() if line]

    def delete_branch(self, name: str) -> None:
        """Delete one remote branch, keeping its head under a ``replaced/`` tag first.

        Nothing dev-org deletes is lost for good (t-GH-873): the head is read
        and kept as a tag on the remote before the delete, and a keep that
        cannot be written raises, so the branch is never deleted unkept.
        """
        sha = self._run("api", f"repos/{self._repo}/git/ref/heads/{name}", "--jq", ".object.sha").strip()
        tag = branches.keep_tag(branches.REPLACED_PREFIX, name)
        self._run(
            "api",
            "-X",
            "POST",
            f"repos/{self._repo}/git/refs",
            "-f",
            f"ref=refs/tags/{tag}",
            "-f",
            f"sha={sha}",
        )
        self._run("api", "-X", "DELETE", f"repos/{self._repo}/git/refs/heads/{name}")

    def ensure_label(self, name: str) -> None:
        """Make sure a label exists; an existing one is left as it is."""
        self._run("label", "create", name, "-R", self._repo, "--force")

    def file_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        """File one issue and return its number, read from the address gh prints."""
        args = ["issue", "create", "-R", self._repo, "--title", title, "--body", body]
        for label in labels:
            args += ["--label", label]
        url = self._run(*args).strip().splitlines()[-1]
        return url.rsplit("/", 1)[-1]
