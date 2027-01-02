"""The GitHub adapter's pull request actions (issue #1578, slice G2 of epic #1026).

Opening, listing, reviewing, merging and releasing pull requests, and the
branch deletes that go with them. ``GitHubAdapter`` mixes this class in;
callers keep importing the adapter from ``dev_org.adapters.gateway.github``.
"""

from __future__ import annotations

import contextlib
import json
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github.client import GitHubClient
from dev_org.adapters.gateway.github.shapes import (
    failed_checks,
    head_sha,
    required_check_names,
    shape_open_pr,
    shape_pull_request_v1,
    shape_review,
    unfinished_checks,
)
from dev_org.model.contracts.adapter_contracts.gateway import (
    BehindMainRefusedError,
    ClosedRefusedError,
    DraftRefusedError,
    RebaseRefusedError,
)
from dev_org.model.names.branches import is_delivery_branch

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: GitHub's words when a branch update has nothing to do, lower case.
_ALREADY_UPDATED = ("up to date", "up-to-date", "no new commits on the base branch")

#: GitHub's words when it will not arm auto-merge because nothing is left to wait for, lower case.
_ALREADY_CLEAN = "is in clean status"
# Another PR landed on main while gh merged this one at once (PR #3664), or before (PR #4997):
# either way the PR is now behind main, so a second ask arms it.
_BEHIND_MAIN = ("base branch was modified", "head branch is out of date")
# GitHub's named refusals to arm, lower case, and the contract's error for each.
_NAMED_REFUSALS: tuple[tuple[str, type[RuntimeError]], ...] = (
    ("can't be rebased", RebaseRefusedError),  # an early commit conflicts with main (issue #4727)
    ("pull request is a draft", DraftRefusedError),  # drafted by another pass since the read (issue #4868)
    ("pull request is closed", ClosedRefusedError),  # closed since the pass read it (issue #5014)
    # Reached only after the second ask: the branch stays behind main (issue #6688).
    *((words, BehindMainRefusedError) for words in _BEHIND_MAIN),
)
# GitHub's words when a PR has no auto-merge left to turn off, such as one closed since it was read
# (PR #3735), lower case.
_NOTHING_ARMED = "can't disable auto-merge for this pull request"


def _raise_named_refusal(error: RuntimeError) -> None:
    """Raise the contract's named error when GitHub's refusal to arm is one it names."""
    text = str(error).lower()
    for words, named in _NAMED_REFUSALS:
        if words in text:
            raise named(str(error)) from error


def _merged_delivery_of(raw: Mapping[str, object], number: str) -> bool:
    """Whether the pull request ``raw`` merged from a delivery branch of issue ``number``."""
    head = raw.get("head")
    branch = str(head.get("ref") or "") if isinstance(head, dict) else ""
    return bool(raw.get("merged_at")) and branch.startswith(f"devorg/{number}-")


def _merged_pr_numbers(events: Sequence[Mapping[str, object]]) -> list[str]:
    """The merged pull requests an issue's timeline names as cross-references, oldest first."""
    return [number for number in map(_merged_reference, events) if number]


def _merged_reference(event: Mapping[str, object]) -> str | None:
    """The number of the merged pull request one timeline event refers to, or None."""
    source = event.get("source")
    if not isinstance(source, dict) or not isinstance(source.get("issue"), dict):
        return None
    issue = source["issue"]
    pull = issue.get("pull_request")
    return str(issue.get("number")) if isinstance(pull, dict) and pull.get("merged_at") else None


class PartialTagNotConfirmedError(RuntimeError):
    """GitHub did not show a tag holding the head, so nothing was closed (GIT-R32)."""

    def __init__(self, *, pr: str, tag: str, found: str) -> None:
        """Name the pull request left open, the tag, and what GitHub showed."""
        super().__init__(f"PR #{pr} left open: tag {tag} not confirmed at its head ({found})")


class GitHubPullsMixin(GitHubClient):
    """The pull request half of the ``GitPrAdapter`` contract, mixed into ``GitHubAdapter``."""

    if TYPE_CHECKING:

        def remove_issue_label(self, external_id: str, label: str) -> None:
            """Remove one label from an issue or pull request; the adapter's board half carries it."""

    # -- GitPrAdapter contract (section 4) -----------------------------------

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Create a branch from base and return its ref, or reuse the existing one.

        dev-org publishes only a branch its own naming made (GIT-R2): a name
        that is not a delivery branch of the GIT-E8 pattern is someone else's
        and is refused rather than touched.
        """
        del commit_message  # part of the contract; the branch ref is the identifier
        if not is_delivery_branch(branch):
            error = f"refusing to publish {branch!r}: it is not a delivery branch (GIT-E8)"
            raise RuntimeError(error)
        try:
            self._api(
                "POST",
                f"/repos/{self.repo}/git/refs",
                body={"ref": f"refs/heads/{branch}", "sha": self._base_sha(base)},
            )
        except RuntimeError as exc:
            if "already exists" in str(exc) or "Reference already exists" in str(exc):
                return branch  # idempotent: the branch is already there
            raise
        return branch

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR for a branch; a duplicate for the same branch returns the existing PR.

        ``draft`` opens the PR as a draft (GitHub rejects a merge of a draft
        by policy, so a partial delivery or a failed verification cannot be
        promoted by accident, issue #251). ``labels`` are the label names to
        apply once the PR exists; the pulls API cannot carry them at creation,
        so they are added through the issues labels endpoint afterwards.
        """
        existing = self.find_pr(branch=branch)
        if existing is not None:
            return existing
        pr = self._api(
            "POST",
            f"/repos/{self.repo}/pulls",
            body={"head": branch, "base": "main", "title": title, "body": body, "draft": draft},
        )
        number = str(pr["number"])
        if labels:
            # The issues/labels endpoint answers with a *list* of the applied
            # labels, not a single object; _api_list is the right reader. Using
            # _api here made every partial (draft) delivery fail after the PR
            # and labels were already applied, and stopped the loop (issue
            # #251 draft mechanism).
            self._api_list(
                "POST",
                f"/repos/{self.repo}/issues/{number}/labels",
                body={"labels": list(labels)},
            )
        return number

    def find_pr(self, *, branch: str) -> str | None:
        """Find the open PR for a branch, or None."""
        prs = self._api_list("GET", f"/repos/{self.repo}/pulls?state=open&head={self._head_ref(branch)}")
        return str(prs[0]["number"]) if prs else None

    def pull_request_v1(self, external_id: str) -> dict[str, object] | None:
        """One issue's pull request as ``dev-org.pull-request.v1``, or None.

        A delivery branch names its issue -- ``devorg-t-GH-<n>-fix`` today,
        ``devorg/<n>-...`` in the board grammar -- so the PR is found by
        branch across every state (open, merged, closed). An issue with no
        delivery PR returns None; a field GitHub cannot answer reads null,
        never a guess (GIT-R26), and a state that cannot be read says
        ``unknown``.
        """
        number = external_id.removeprefix("GH-")
        branches = {f"devorg-t-GH-{number}-fix", f"devorg/{number}-fix", f"devorg/{number}-"}
        prs = self._api_list("GET", f"/repos/{self.repo}/pulls?state=all&per_page=100")
        for raw in prs:
            head = raw.get("head") or {}
            if str(head.get("ref") or "") not in branches:
                continue
            return shape_pull_request_v1(raw)
        return None

    # -- MergeAdapter contract (t-GH-266) ------------------------------------

    def list_open_prs(self) -> list[dict[str, object]]:
        """Open PRs shaped for the merge decision; reviews and files are read separately."""
        prs = self._api_list("GET", f"/repos/{self.repo}/pulls?state=open&per_page=100")
        return [shape_open_pr(pr) for pr in prs]

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        """The open delivery PR of an issue, shaped for the split check.

        A delivery branch names its issue -- ``devorg/<n>-<slug>`` in the
        board grammar -- so an open PR's branch is matched on that shape,
        with the number and the trailing dash keeping #1 from matching #16's
        branch. dev-org never recognizes the generation-1
        ``devorg-t-GH-<n>-fix`` form as its own, so it is never matched and
        never touched (GIT-R2).
        """
        number = external_id.removeprefix("GH-")
        for pr in self.list_open_prs():
            branch = str(pr.get("branch") or "")
            if is_delivery_branch(branch) and branch.startswith(f"devorg/{number}-"):
                return {"number": pr.get("number"), "draft": pr.get("draft"), "labels": pr.get("labels")}
        return None

    def merged_pr_for_issue(self, *, issue: str) -> str | None:
        """The newest merged delivery PR whose branch names ``issue``, or None (issue #3261).

        The 100 most recently changed closed PRs are read first. A replacement
        older than those is found through the issue's own timeline, so it is
        not missed and its old PR never waits open for nothing (issue #6767).
        """
        number = issue.removeprefix("GH-")
        prs = self._api_list(
            "GET", f"/repos/{self.repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100"
        )
        found = next((str(raw.get("number")) for raw in prs if _merged_delivery_of(raw, number)), None)
        return found or self._merged_pr_in_timeline(number)

    def _merged_pr_in_timeline(self, number: str) -> str | None:
        """The newest merged delivery PR that the timeline of issue ``number`` names, or None."""
        events = self._api_pages(f"/repos/{self.repo}/issues/{number}/timeline")
        for candidate in reversed(_merged_pr_numbers(events)):
            if _merged_delivery_of(self._api("GET", f"/repos/{self.repo}/pulls/{candidate}"), number):
                return candidate
        return None

    def recently_merged_prs(self) -> list[dict[str, object]]:
        """The last merged PRs, newest change first, each with its body and ``merged_at`` (issue #5470)."""
        prs = self._api_list(
            "GET", f"/repos/{self.repo}/pulls?state=closed&sort=updated&direction=desc&per_page=50"
        )
        return [
            {**shape_open_pr(raw), "merged_at": raw.get("merged_at")} for raw in prs if raw.get("merged_at")
        ]

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Remove the named labels from a pull request, one call each (GIT-R20).

        A pull request is an issue on GitHub, so the issues labels endpoint
        carries the removal; the labels come off together in this one step,
        and each name is deleted alone, never the whole set.
        """
        for label in labels:
            self.remove_issue_label(pr, label)

    def request_reviewers(self, *, pr: str, reviewers: list[str]) -> None:
        """Ask reviewers to review the PR again (issue #1333)."""
        self._api("POST", f"/repos/{self.repo}/pulls/{pr}/requested_reviewers", body={"reviewers": reviewers})

    def pr_files(self, *, pr: str) -> list[str]:
        """The paths a PR changes, for the caller's risk classifier."""
        files = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/files?per_page=100")
        return [str(item.get("filename") or "") for item in files]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        """The PR's reviews, shaped, with their line comments (GIT-R28).

        Each review carries its author's login, its state (``APPROVED``,
        ``CHANGES_REQUESTED``, ``COMMENTED``, ...), its text and the line
        comments that review made, so the caller can read what a review
        asked for and who approved. ``status_only`` marks a review that is
        present but neither approves nor requests changes -- evidence of a
        look, not a decision, which is why it never counts as an approval.
        ``state``/``blocking`` keep the merge gate's shape; ``commit_id`` is the head reviewed.
        """
        reviews = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/reviews?per_page=100")
        comments = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/comments?per_page=100")
        return [shape_review(review, comments) for review in reviews]

    def approving_reviews(self, *, pr: str) -> tuple[str, ...]:
        """The logins whose review approved the PR, newest first (GIT-R23).

        An approval names a person who looked and said yes; a ``status_only``
        review never does. The merge record uses this to say who approved the
        merge, or reports the merge rested on the checks alone.
        """
        logins: list[str] = []
        seen: set[str] = set()
        for review in self.pr_reviews(pr=pr):
            if str(review.get("state") or "") != "APPROVED":
                continue
            login = review.get("user")
            if login and str(login) not in seen:
                seen.add(str(login))
                logins.append(str(login))
        return tuple(logins)

    def branch_protection(self) -> dict[str, object]:
        """Whether the base branch requires checks and strict up-to-date.

        An unreadable protection endpoint is reported as neither, so the
        merge service fails closed rather than assuming a safety net.
        """
        try:
            data = self._api("GET", f"/repos/{self.repo}/branches/main/protection")
        except RuntimeError:
            return {"required_checks": False, "strict": False}
        checks = data.get("required_status_checks")
        if not isinstance(checks, dict):
            return {"required_checks": False, "strict": False}
        contexts = checks.get("contexts")
        named = checks.get("checks")
        has_checks = bool(contexts) or bool(named)
        return {"required_checks": has_checks, "strict": bool(checks.get("strict"))}

    def arm_auto_merge(self, *, pr: str, actor: str, context: Mapping[str, object]) -> None:
        """Arm GitHub auto-merge for one PR through the gh CLI.

        The command is exactly ``gh pr merge --auto --rebase``: GitHub then
        merges only when the required checks pass on the strict, up-to-date
        head. ``actor`` and ``context`` are the gateway's policy evidence;
        the CLI command itself is the same whichever service identity runs it.

        gh merges a PR it reads as clean at once. GitHub may still be working
        that state out when gh reads it, and then refuse to arm because the PR
        turned clean (issue #2881); the merge gh would have made is asked for
        here instead. The branch protection still holds for it.

        When another PR lands on main in the same moment, GitHub refuses gh's
        merge with "Base branch was modified" (PR #3664). The PR is then behind
        main, so the arm is asked for once more and GitHub arms it instead.
        "Head branch is out of date" is the same race seen a moment later
        (PR #4997), and is asked for once more too. When the second ask gets
        either answer again, the branch stays behind main, as PR #6665 did on
        01.01; that is raised as the contract's ``BehindMainRefusedError``
        (issue #6688).

        GitHub refuses with "This branch can't be rebased" when one commit
        conflicts with main though the whole branch does not (PR #4625); that
        is raised as the contract's ``RebaseRefusedError``. A PR drafted since
        the caller read it is refused as "is a draft", raised as
        ``DraftRefusedError`` (issue #4868), and a PR closed since the read
        as ``ClosedRefusedError`` (issue #5014).
        """
        del actor, context  # the gateway service already enforced them
        arm = ["pr", "merge", "--auto", "--rebase", pr, "--repo", self.repo]
        try:
            try:
                self._run_gh(arm)
            except RuntimeError as error:
                if not any(words in str(error).lower() for words in _BEHIND_MAIN):
                    raise
                self._run_gh(arm)
        except RuntimeError as error:
            _raise_named_refusal(error)
            if _ALREADY_CLEAN not in str(error).lower():
                raise
            self._run_gh(["pr", "merge", "--rebase", pr, "--repo", self.repo])

    def disarm_auto_merge(self, *, pr: str) -> None:
        """Turn off auto-merge for one PR through the gh CLI.

        A PR closed, merged or disarmed since the caller read it has no
        auto-merge left, and GitHub refuses to turn it off (PR #3735). Nothing
        will merge that PR, which is all a disarm is for, so that refusal is
        done; every other refusal is raised.
        """
        try:
            self._run_gh(["pr", "merge", "--disable-auto", pr, "--repo", self.repo])
        except RuntimeError as error:
            if _NOTHING_ARMED not in str(error).lower():
                raise

    def rebase_pr(self, *, pr: str) -> bool:
        """Ask GitHub to update one PR branch with a rebase.

        Returns False on a conflict or any other refusal, so the caller leaves
        the PR alone instead of force-resolving it (issue 13).
        """
        try:
            self._api(
                "PUT",
                f"/repos/{self.repo}/pulls/{pr}/update-branch",
                body={"update_method": "rebase"},
            )
        except RuntimeError as error:
            # A branch that already holds main's commits is updated: GitHub
            # says "There are no new commits on the base branch." (12.12).
            message = str(error).lower()
            return any(words in message for words in _ALREADY_UPDATED)
        return True

    def pr_merged(self, *, pr: str) -> bool:
        """Whether one PR has merged."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        return bool(data.get("merged") or data.get("merged_at"))

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        """The merge commit of a merged PR, or None when it has not merged.

        GitHub's PR object names ``merge_commit_sha`` only once the PR has
        been merged, so the caller can tell a merge (and its commit) from a
        closure without merging itself.
        """
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        if not (data.get("merged") or data.get("merged_at")):
            return None
        merger = data.get("merged_by")
        login = str(merger.get("login") or "") if isinstance(merger, dict) else ""
        return {"merged": True, "merge_commit": str(data.get("merge_commit_sha") or ""), "merged_by": login}

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        """Whether one PR can still merge, as GitHub sees it.

        ``state`` is the PR's ``mergeable_state`` (``behind``, ``dirty``,
        ``clean``, ``blocked``, ``unstable``, ``unknown``). ``failed_checks`` names the
        required checks whose latest run on the head failed (any, with no protection readable).
        ``unfinished_checks`` names those still running or never started, None when unreadable.
        """
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        state = str(data.get("mergeable_state") or "unknown").lower()
        sha = head_sha(data)
        if not sha:
            return {"state": state, "failed_checks": []}
        runs = self._api("GET", f"/repos/{self.repo}/commits/{sha}/check-runs?per_page=100")
        required = self._required_check_names()
        return {
            "state": state,
            "failed_checks": failed_checks(runs, required),
            "unfinished_checks": unfinished_checks(runs, required),
        }

    def _required_check_names(self) -> frozenset[str]:
        """The required check names on the base branch; empty when unreadable."""
        try:
            data = self._api("GET", f"/repos/{self.repo}/branches/main/protection")
        except RuntimeError:
            return frozenset()
        return required_check_names(data)

    def pr_work(self, *, pr: str) -> dict[str, object]:
        """The measured work of one pull request: commits and the diff size.

        ``commits`` is the PR's distinct commit count and ``diff`` the size of
        its changes (``files`` changed, ``additions`` and ``deletions``) as
        GitHub reports them on ``GET /pulls/{pr}``. This is the concrete,
        per-delivery measure of work done (t-GH-501): a poll that only
        advances a timestamp adds no commit and no diff, so it never reads as
        work here. Every part that GitHub did not report is ``None`` (unknown,
        never 0), so a reader never mistakes an empty figure for a zero-work
        delivery. Returns the measured record; the caller owns best-effort.
        """
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        commits = data.get("commits")
        diff = {
            "files": data.get("changed_files"),
            "additions": data.get("additions"),
            "deletions": data.get("deletions"),
        }
        return {
            "commits": commits if isinstance(commits, int) and not isinstance(commits, bool) else None,
            "diff": {
                key: value
                for key, value in diff.items()
                if isinstance(value, int) and not isinstance(value, bool)
            },
        }

    def merge_pr(self, *, pr: str, actor: str = "dev-org") -> str:
        """Merge one pull request by rebase, with no merge commit (GIT-R21).

        The command is exactly ``gh pr merge <pr> --rebase --delete-branch``:
        the branch is rebased onto main and the base fast-forwarded, so the
        history stays linear and the merged branch is cleaned up in the same
        step (GIT-R25). The installation token performs the merge, so it is
        dev-org's identity on the record, never a person's login. The
        rebase re-creates the delivery commits, which keeps their author
        (dev-org, GIT-R9) and sets the committer to the merging identity too.
        ``actor`` is the gateway's evidence; the command itself is the same
        whichever service identity runs it. Returns the base head afterwards.
        """
        del actor  # the token is the identity; dev-org merges as itself
        self._run_gh(["pr", "merge", "--rebase", "--delete-branch", pr, "--repo", self.repo])
        return self._base_sha("main")

    def delete_remote_branch(self, branch: str) -> str | None:
        """Delete one branch on the remote, keeping its head first (t-GH-873).

        The rebase merge already deletes its branch when the repository is
        set up for it; this is the explicit fallback for a branch a merge or
        a person left behind, so a finished delivery never leaves dead weight
        on the remote (GIT-R25). The branch's head is kept under a
        ``replaced/`` tag before the delete, and the delete is refused when
        that tag cannot be written, so no branch dev-org deletes is lost for
        good (the owner's first rule). Returns the tag that kept the head, or
        None when the branch was already gone; the caller names it in its trace
        event. A branch that is already gone is left alone.
        """
        kept = self._keep_branch_head(branch, prefix="replaced")
        if kept is None:
            return None  # the branch is already gone; nothing to keep or delete
        try:
            self._run_gh(["api", "--method", "DELETE", f"/repos/{self.repo}/git/refs/heads/{branch}"])
        except RuntimeError as error:
            if "404" in str(error) or "not found" in str(error).lower():
                # the branch disappeared after being kept; the tag still points at it
                return kept
            raise
        return kept

    def _keep_branch_head(self, branch: str, *, prefix: str) -> str | None:
        """Keep a branch's head under a ``prefix/`` tag; refuse to lose it.

        This is the one guard every branch delete and force-push goes through
        (the owner's first rule, t-GH-873): the branch's head is read and kept
        as a lightweight tag on origin under ``prefix/<branch>/<utc>`` *before*
        any destroy, and a destroy a caller means to perform is refused when
        the tag cannot be written. Returns the tag name, or None when the
        branch is already gone (nothing was lost, so nothing is kept). Raises
        when the branch exists but its head cannot be kept, so a caller must
        not go on to destroy it.
        """
        sha = self._branch_head_sha(branch)
        if sha is None:
            return None
        tag = f"{prefix}/{branch}/{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
        self._create_tag_if_absent(tag, sha=sha)
        return tag

    def _branch_head_sha(self, branch: str) -> str | None:
        """The head sha of one branch, or None when the branch does not exist."""
        try:
            data = self._api("GET", f"/repos/{self.repo}/git/ref/heads/{branch}")
        except RuntimeError as error:
            if "404" in str(error) or "not found" in str(error).lower():
                return None
            raise
        obj = data.get("object") or {}
        sha = obj.get("sha")
        return str(sha) if isinstance(sha, str) else None

    def main_head_sha(self) -> str:
        """The current head of main."""
        return self._base_sha("main")

    _PARTIAL_RELEASE_ATTEMPTS = 3  # t-GH-606: bounded retries before the issue is stranded

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Preserve a partial delivery's work and release its issue (BH3, BL5).

        A partial or draft PR is never merged, but it must not leave its own
        issue unpickable. This tags the PR's head on origin under a stable label
        naming the issue and the moment, closes the draft PR, and removes the
        branch's claim on the issue — so the work is preserved on origin and the
        issue is eligible again (its ``has_open_pr`` and ``has_branch`` claims
        fall away). The tag name is returned so the caller logs it. Idempotent:
        a tag that already exists is reused, and a PR already closed is left
        closed. The tag is the durable record; the branch removal is the release.
        """
        if not head_sha:
            head_sha = self._head_sha_of_pr(pr)
        tag = self._partial_tag_name(issue=issue)
        if not head_sha:
            raise PartialTagNotConfirmedError(pr=pr, tag=tag, found="no head sha")
        last_error: Exception | None = None
        for attempt in range(1, self._PARTIAL_RELEASE_ATTEMPTS + 1):
            # a transient API error must not strand the issue (t-GH-606)
            try:
                self._create_tag_if_absent(tag, sha=head_sha)
                # GIT-R32: nothing closes until GitHub shows the tag at the head.
                self._confirm_tag_holds(pr=pr, tag=tag, sha=head_sha)
                # Close the draft PR; a closed PR stops counting as the issue's open PR.
                self._api("PATCH", f"/repos/{self.repo}/pulls/{pr}", body={"state": "closed"})
                # Remove the branch claim that also marks the issue held.
                with contextlib.suppress(RuntimeError):
                    self._api("DELETE", f"/repos/{self.repo}/git/refs/heads/{branch}")
            except (
                urllib.error.HTTPError,
                urllib.error.URLError,
                json.JSONDecodeError,
                TimeoutError,
            ) as error:
                last_error = error
                if attempt < self._PARTIAL_RELEASE_ATTEMPTS:
                    time.sleep(attempt * 2)  # short bounded backoff before the next try
            else:
                return tag
        if last_error is not None:
            raise last_error
        return tag  # pragma: no cover - the retried sequence always returns or raises

    def _head_sha_of_pr(self, pr: str) -> str:
        """The current head sha of one PR, read from GitHub."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        head = data.get("head")
        sha = head.get("sha") if isinstance(head, dict) else None
        return str(sha or "")

    @staticmethod
    def _partial_tag_name(*, issue: str) -> str:
        """One stable tag name for a released partial delivery (BH3).

        ``partial/<issue>/<utc>`` names the issue and the release moment so a
        person can tell one release from another and find the preserved work
        again; the seconds-resolution UTC time makes repeated releases of the
        same issue each get their own tag, never overwriting an earlier one.
        """
        moment = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return f"partial/{issue}/{moment}"

    def _create_tag_if_absent(self, tag: str, *, sha: str) -> None:
        """Create a lightweight tag on origin at ``sha`` unless it already exists."""
        try:
            self._api(
                "POST",
                f"/repos/{self.repo}/git/refs",
                body={"ref": f"refs/tags/{tag}", "sha": sha},
            )
        except RuntimeError as exc:
            if "already exists" not in str(exc).lower() and "Reference already exists" not in str(exc):
                raise

    def _confirm_tag_holds(self, *, pr: str, tag: str, sha: str) -> None:
        """Read ``refs/tags/<tag>`` back and refuse unless it points at ``sha``."""
        try:
            ref = self._api("GET", f"/repos/{self.repo}/git/ref/tags/{tag}")
        except RuntimeError as exc:
            raise PartialTagNotConfirmedError(pr=pr, tag=tag, found="no tag") from exc
        target = ref.get("object") if isinstance(ref, dict) else None
        found = str(target.get("sha") or "") if isinstance(target, dict) else ""
        if found != sha:
            raise PartialTagNotConfirmedError(pr=pr, tag=tag, found=found or "no tag")

    def _base_sha(self, base: str) -> str:
        ref = self._api("GET", f"/repos/{self.repo}/git/ref/heads/{base}")
        sha = ref["object"]["sha"]
        if not isinstance(sha, str):
            msg = "git ref endpoint returned no sha string"
            raise TypeError(msg)
        return sha

    def _head_ref(self, branch: str) -> str:
        owner = self.repo.split("/")[0]
        return f"{owner}:{branch}"
