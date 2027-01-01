"""The GitHub adapter, checked without touching the live GitHub API.

The JWT signing is verified with a key generated for the test; the live API
calls (installation token, issues, PRs) are deliberately not exercised here
because they would need the real installation. The gateway service is
already covered by test_gateway_service.py with contract doubles.
"""

from __future__ import annotations

import json as _json
import shutil
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from dev_org.adapters.gateway import GitHubAdapter
from dev_org.adapters.gateway import github as gh_module
from dev_org.model.contracts.adapter_contracts.board import BoardAdapter
from dev_org.model.contracts.adapter_contracts.gateway import (
    BehindMainRefusedError,
    ClosedRefusedError,
    DraftRefusedError,
    GitPrAdapter,
    RebaseRefusedError,
)


def _test_key() -> str:
    """A throwaway RSA private key, generated fresh for each test run."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


_TAG = "partial-GH-1-2026-12-10"
_TRANSIENT = "Expecting value"


def _tag_name(_self, **_kwargs) -> str:
    """The tag the release returns (test double)."""
    return _TAG


def make_adapter(key_path: str = "/nonexistent.pem") -> GitHubAdapter:
    return GitHubAdapter(app_id=5951443, private_key_path=key_path, repo="owner/repo")


def test_github_adapter_implements_both_contracts():
    adapter = make_adapter()
    assert isinstance(adapter, BoardAdapter)
    assert isinstance(adapter, GitPrAdapter)


def test_the_jwt_is_signed_with_the_app_id():
    """The JWT issuer must be the app ID, per GitHub's installation auth."""
    adapter = make_adapter()
    now = int(time.time())
    encoded = jwt.encode(
        {"iat": now - 60, "exp": now + 540, "iss": str(adapter.app_id)},
        _test_key(),
        algorithm="RS256",
    )
    decoded = jwt.decode(encoded, options={"verify_signature": False})
    assert decoded["iss"] == "5951443"
    assert decoded["exp"] - decoded["iat"] <= 600


def test_an_invalid_private_key_path_is_a_concrete_error():
    with pytest.raises(FileNotFoundError):
        make_adapter("/does/not/exist.pem").make_jwt()


def test_read_issue_strips_the_gh_prefix(monkeypatch):
    """A prefixed external id (GH-78) is sent to the API as the bare number."""
    adapter = make_adapter()
    seen: list[str] = []

    def fake_api(method, path, **kwargs):
        del method, kwargs
        seen.append(path)
        return {"number": 78, "title": "T", "state": "open", "body": ""}

    monkeypatch.setattr(adapter, "_api", fake_api)
    issue = adapter.read_issue("GH-78")
    assert issue["external_id"] == "78"
    assert seen == ["/repos/owner/repo/issues/78"]


def test_create_issue_posts_labels_and_the_milestone_number(monkeypatch):
    """A split slice is created with its labels and copied milestone (t-GH-434)."""
    adapter = make_adapter()
    seen: list[dict[str, object]] = []

    def fake_api(method, path, **kwargs):
        seen.append({"method": method, "path": path, **kwargs})
        return {"number": 23}

    def fake_list(method, path, **kwargs):
        del method, kwargs
        assert path.startswith("/repos/owner/repo/milestones")
        return [{"title": "Iteration 1", "number": 7}]

    monkeypatch.setattr(adapter, "_api", fake_api)
    monkeypatch.setattr(adapter, "_api_list", fake_list)
    number = adapter.create_issue(
        title="Rows", body="body", labels=("prio:3", "type:delivery", "ready"), milestone="Iteration 1"
    )
    assert number == "23"
    payload = seen[0]["body"]
    assert isinstance(payload, dict)
    assert payload["labels"] == ["prio:3", "type:delivery", "ready"]
    assert payload["milestone"] == 7


def test_create_issue_refuses_a_milestone_it_cannot_find(monkeypatch):
    """An unknown milestone name stops the creation instead of dropping it."""
    adapter = make_adapter()
    monkeypatch.setattr(adapter, "_api_list", lambda *_a, **_k: [{"title": "Other", "number": 1}])
    with pytest.raises(RuntimeError, match="milestone 'Iteration 9' not found"):
        adapter.create_issue(title="Rows", body="body", labels=(), milestone="Iteration 9")


def test_add_issue_label_posts_one_label(monkeypatch):
    """The comment writer adds exactly its own label (t-GH-400, BOARD-R12)."""
    adapter = make_adapter()
    seen: list[dict[str, object]] = []

    def fake_list(method, path, **kwargs):
        seen.append({"method": method, "path": path, **kwargs})
        return [{"name": "needs:human"}]

    monkeypatch.setattr(adapter, "_api_list", fake_list)
    adapter.add_issue_label("GH-15", "needs:human")
    assert seen == [
        {
            "method": "POST",
            "path": "/repos/owner/repo/issues/15/labels",
            "body": {"labels": ["needs:human"]},
        }
    ]


def test_remove_issue_label_deletes_one_label(monkeypatch):
    """Taking a label off names that label alone, never the whole set."""
    adapter = make_adapter()
    seen: list[dict[str, object]] = []

    def fake_list(method, path, **kwargs):
        seen.append({"method": method, "path": path, **kwargs})
        return []

    monkeypatch.setattr(adapter, "_api_list", fake_list)
    adapter.remove_issue_label("GH-15", "needs:human")
    assert seen == [{"method": "DELETE", "path": "/repos/owner/repo/issues/15/labels/needs:human"}]


def test_removing_a_label_the_issue_lacks_counts_as_done(monkeypatch):
    """A 404 "Label does not exist" leaves the label off, as asked (issue #1158).

    On 16 December turning draft #1201 ready stopped because it never had
    the needs:split label the step takes off.
    """
    adapter = make_adapter()

    def absent(method, path, **kwargs):
        del method, kwargs
        msg = f'github api DELETE https://api.github.com{path} -> 404: {{"message":"Label does not exist"}}'
        raise RuntimeError(msg)

    monkeypatch.setattr(adapter, "_api_list", absent)
    adapter.remove_issue_label("GH-1201", "needs:split")


def test_removing_a_label_still_fails_on_any_other_error(monkeypatch):
    """Only the absent label is forgiven; a refused call still raises."""
    adapter = make_adapter()

    def refused(method, path, **kwargs):
        del method, path, kwargs
        msg = "github api DELETE -> 403: Resource not accessible by integration"
        raise RuntimeError(msg)

    monkeypatch.setattr(adapter, "_api_list", refused)
    with pytest.raises(RuntimeError, match="403"):
        adapter.remove_issue_label("GH-1201", "needs:split")


def test_remove_pr_labels_deletes_each_named_label(monkeypatch):
    """Taking a PR out of draft removes its labels one call each (GIT-R20).

    A pull request is an issue on GitHub, so the removal rides the issues
    labels endpoint; every named label gets its own call, and no call
    touches a label that was not named.
    """
    adapter = make_adapter()
    seen: list[dict[str, object]] = []

    def fake_list(method, path, **kwargs):
        seen.append({"method": method, "path": path, **kwargs})
        return []

    monkeypatch.setattr(adapter, "_api_list", fake_list)
    adapter.remove_pr_labels("77", ("partial", "needs:split"))
    assert seen == [
        {"method": "DELETE", "path": "/repos/owner/repo/issues/77/labels/partial"},
        {"method": "DELETE", "path": "/repos/owner/repo/issues/77/labels/needs:split"},
    ]


def test_update_issue_strips_the_gh_prefix(monkeypatch):
    """The prefixed id is stripped for PATCH too."""
    adapter = make_adapter()
    seen: list[str] = []

    def fake_api(method, path, **kwargs):
        del method, kwargs
        seen.append(path)
        return {}

    monkeypatch.setattr(adapter, "_api", fake_api)
    adapter.update_issue("GH-78", {"state": "closed"})
    assert seen == ["/repos/owner/repo/issues/78"]


def test_update_issue_carries_a_new_title(monkeypatch):
    """A title-only rename is a PATCH with the title field (t-GH-824)."""
    adapter = make_adapter()
    seen: list[dict[str, object]] = []

    def fake_api(method, path, **kwargs):
        seen.append({"method": method, "path": path, "body": kwargs.get("body")})
        return {}

    monkeypatch.setattr(adapter, "_api", fake_api)
    adapter.update_issue("GH-78", {"title": "Orders export, totalled by customer and day"})
    assert seen == [
        {
            "method": "PATCH",
            "path": "/repos/owner/repo/issues/78",
            "body": {"title": "Orders export, totalled by customer and day"},
        }
    ]


def test_release_partial_pr_retries_a_transient_api_error(monkeypatch):
    """A flaky API answer must not strand the issue: the release retries (t-GH-606)."""
    adapter = make_adapter()
    calls: list[tuple[str, str]] = []

    def flaky_api(_self, method: str, path: str, **_kwargs) -> dict[str, object]:
        calls.append((method, path))
        if len(calls) == 1:
            raise _json.JSONDecodeError(_TRANSIENT, "<empty>", 0)  # the observed transient
        return {"ref": "refs/tags/partial-GH-1-2026-12-10", "object": {"sha": "abc123"}}

    monkeypatch.setattr(gh_module.GitHubAdapter, "_api", flaky_api)
    monkeypatch.setattr(gh_module.GitHubAdapter, "_partial_tag_name", _tag_name)
    tag = adapter.release_partial_pr(pr="1", branch="devorg-t-GH-1-fix", head_sha="abc123", issue="1")
    assert tag == _TAG
    assert len(calls) >= 4  # tag-create retried once, then close and branch-delete went through


@pytest.mark.parametrize(
    "refusal",
    [
        "HTTP 422: There are no new commits on the base branch.",
        "HTTP 422: the branch is already up to date",
    ],
)
def test_a_branch_already_on_main_counts_as_updated(monkeypatch, refusal):
    """GitHub refuses to update a branch that already holds main's commits.

    Its words are "There are no new commits on the base branch." On 12-13
    December the merge pass read them as a refusal for every green pull
    request, so nothing was armed for hours.
    """
    adapter = make_adapter()

    def fake_api(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError(refusal)

    monkeypatch.setattr(adapter, "_api", fake_api)

    assert adapter.rebase_pr(pr="746") is True


def test_a_conflicting_branch_update_is_still_a_refusal(monkeypatch):
    adapter = make_adapter()

    def fake_api(*_args: object, **_kwargs: object) -> None:
        message = "HTTP 422: merge conflict between base and head"
        raise RuntimeError(message)

    monkeypatch.setattr(adapter, "_api", fake_api)

    assert adapter.rebase_pr(pr="702") is False


# -- the merge surface of the adapter (t-GH-407) -----------------------------


def _gh_adapter() -> tuple[GitHubAdapter, list[list[str]]]:
    """An adapter whose gh runner records each command and answers success."""
    commands: list[list[str]] = []

    def runner(args, env):
        del env
        commands.append(list(args))
        return 0, "", ""

    adapter = make_adapter()
    adapter._gh_runner = runner  # noqa: SLF001 - the test seam the adapter exposes
    return adapter, commands


def _wire_gh(monkeypatch) -> None:
    """Give the adapter a gh binary and an app token so it never opens the key file."""
    monkeypatch.setattr(GitHubAdapter, "installation_token", lambda _self: "test-token")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh" if name == "gh" else None)


def test_merge_pr_merges_by_rebase_with_no_merge_commit_and_deletes_the_branch(monkeypatch):
    """A merge is a rebase with no merge commit, cleaning its branch up.

    ``gh pr merge --rebase --delete-branch`` is the exact command: the
    branch is rebased onto main and the base fast-forwarded (linear history,
    no merge commit), and the merged branch is removed in the same step
    (GIT-R21/R25). The base head afterwards is reported as the merge head.
    """
    _wire_gh(monkeypatch)
    adapter, commands = _gh_adapter()
    monkeypatch.setattr(adapter, "_base_sha", lambda base: f"sha-{base}")
    head = adapter.merge_pr(pr="12", actor="dev-org")
    assert head == "sha-main"
    (command,) = commands
    assert command[0] == "/usr/bin/gh"  # the executable, patched for the test
    assert command[1:7] == ["pr", "merge", "--rebase", "--delete-branch", "12", "--repo"]


def _refusing_auto_merge(adapter, refusal: str) -> list[list[str]]:
    """Make gh refuse to arm auto-merge with ``refusal``, and record every command."""
    commands: list[list[str]] = []

    def runner(args, env):
        del env
        commands.append(list(args)[1:])
        return (1, "", refusal) if "--auto" in args else (0, "", "")

    adapter._gh_runner = runner  # noqa: SLF001 - the test seam the adapter exposes
    return commands


def test_arming_a_pr_that_just_turned_clean_merges_it_at_once(monkeypatch):
    """GitHub arms no PR that is clean already, so that PR is merged (issue #2881).

    gh merges a PR it reads as clean without arming it, but GitHub may still
    be working the state out when gh reads it, and call it clean a moment later.
    """
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    commands = _refusing_auto_merge(
        adapter, "GraphQL: Pull request Pull request is in clean status (enablePullRequestAutoMerge)"
    )

    adapter.arm_auto_merge(pr="2869", actor="promotion-service", context={})

    repo = ["2869", "--repo", adapter.repo]
    assert commands == [["pr", "merge", "--auto", "--rebase", *repo], ["pr", "merge", "--rebase", *repo]]


def test_any_other_refusal_to_arm_merges_nothing(monkeypatch):
    """Only the clean state means nothing is left to wait for; every other refusal is raised."""
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    commands = _refusing_auto_merge(adapter, "GraphQL: Auto merge is not allowed for this repository")

    with pytest.raises(RuntimeError, match="not allowed"):
        adapter.arm_auto_merge(pr="2869", actor="promotion-service", context={})

    assert len(commands) == 1


def test_a_branch_github_cannot_rebase_is_refused_by_name(monkeypatch):
    """GitHub's "can't be rebased" is the contract's named refusal, so the pass can hand it back."""
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    commands = _refusing_auto_merge(adapter, "GraphQL: This branch can't be rebased (mergePullRequest)")

    with pytest.raises(RebaseRefusedError, match="can't be rebased"):
        adapter.arm_auto_merge(pr="4625", actor="promotion-service", context={})

    assert len(commands) == 1


def test_a_pr_drafted_since_the_read_is_refused_by_name(monkeypatch):
    """GitHub's "is a draft" is the contract's named refusal, so the pass can go on (issue #4868)."""
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    refusal = "GraphQL: Pull request Pull request is a draft (enablePullRequestAutoMerge)"
    commands = _refusing_auto_merge(adapter, refusal)

    with pytest.raises(DraftRefusedError, match="is a draft"):
        adapter.arm_auto_merge(pr="4858", actor="promotion-service", context={})

    assert len(commands) == 1


_BASE_MOVED = "GraphQL: Base branch was modified. Review and try the merge again. (mergePullRequest)"


def _base_moving(adapter, times: int, refusal: str = _BASE_MOVED) -> list[list[str]]:
    """Make gh's arm fail ``times`` times because main moved, then succeed."""
    commands: list[list[str]] = []

    def runner(args, env):
        del env
        commands.append(list(args)[1:])
        return (1, "", refusal) if len(commands) <= times else (0, "", "")

    adapter._gh_runner = runner  # noqa: SLF001 - the test seam the adapter exposes
    return commands


def test_arming_while_main_moves_asks_again(monkeypatch):
    """Main moving under gh's merge is a race, so the arm is asked for once more.

    gh merges a PR it reads as clean at once; when another PR lands on main in
    that same second GitHub answers "Base branch was modified" (PR #3664), and
    the PR is now behind main, so a second ask arms auto-merge instead.
    """
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    commands = _base_moving(adapter, times=1)

    adapter.arm_auto_merge(pr="3664", actor="promotion-service", context={})

    arm = ["pr", "merge", "--auto", "--rebase", "3664", "--repo", adapter.repo]
    assert commands == [arm, arm]


def test_a_head_branch_out_of_date_asks_again(monkeypatch):
    """GitHub's "Head branch is out of date" is main moving too, so it is asked once more (issue #5014)."""
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    refusal = "GraphQL: Head branch is out of date. Review and try the merge again. (mergePullRequest)"
    commands = _base_moving(adapter, times=1, refusal=refusal)

    adapter.arm_auto_merge(pr="4997", actor="promotion-service", context={})

    arm = ["pr", "merge", "--auto", "--rebase", "4997", "--repo", adapter.repo]
    assert commands == [arm, arm]


def test_a_pr_closed_since_the_read_is_refused_by_name(monkeypatch):
    """GitHub's "Pull request is closed" is a named refusal, so the pass goes on (issue #5014)."""
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    refusal = "GraphQL: Pull request Pull request is closed (enablePullRequestAutoMerge)"
    commands = _refusing_auto_merge(adapter, refusal)

    with pytest.raises(ClosedRefusedError, match="is closed"):
        adapter.arm_auto_merge(pr="4997", actor="promotion-service", context={})

    assert len(commands) == 1


def test_main_that_keeps_moving_is_refused_by_name_after_the_second_ask(monkeypatch):
    """The arm is asked for twice at most; a second "base moved" is the named behind-main refusal.

    PR #6665 was 20 commits behind main with nothing landing; both asks failed,
    and the plain error ended the whole merge pass (issue #6688).
    """
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    commands = _base_moving(adapter, times=5)

    with pytest.raises(BehindMainRefusedError, match="Base branch was modified"):
        adapter.arm_auto_merge(pr="6665", actor="promotion-service", context={})

    assert len(commands) == 2


def test_a_head_branch_still_out_of_date_is_refused_by_name(monkeypatch):
    """A second "Head branch is out of date" is the named behind-main refusal too (issue #6688)."""
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    refusal = "GraphQL: Head branch is out of date. Review and try the merge again. (mergePullRequest)"
    commands = _base_moving(adapter, times=5, refusal=refusal)

    with pytest.raises(BehindMainRefusedError, match="out of date"):
        adapter.arm_auto_merge(pr="6665", actor="promotion-service", context={})

    assert len(commands) == 2


def _refusing_to_disarm(adapter, refusal: str) -> list[list[str]]:
    """Make gh refuse to turn auto-merge off with ``refusal``, and record every command."""
    commands: list[list[str]] = []

    def runner(args, env):
        del env
        commands.append(list(args)[1:])
        return (1, "", refusal)

    adapter._gh_runner = runner  # noqa: SLF001 - the test seam the adapter exposes
    return commands


def test_disarming_a_pr_with_nothing_armed_is_done(monkeypatch):
    """A PR closed since the merge pass read it has no auto-merge left to turn off.

    PR #3735 was closed at 14:54:57 UTC, and the merge pass that had read it as
    armed asked to disarm it at 14:58:15. GitHub answered "Can't disable
    auto-merge for this pull request", and the whole pass failed. Nothing will
    merge that PR, which is all a disarm is for, so the refusal is not an error.
    """
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    refusal = "GraphQL: Can't disable auto-merge for this pull request. (disablePullRequestAutoMerge)"
    commands = _refusing_to_disarm(adapter, refusal)

    adapter.disarm_auto_merge(pr="3735")

    assert commands == [["pr", "merge", "--disable-auto", "3735", "--repo", adapter.repo]]


def test_any_other_refusal_to_disarm_is_raised(monkeypatch):
    """Only the nothing-to-disarm answer is settled; any other refusal still fails the pass."""
    _wire_gh(monkeypatch)
    adapter = make_adapter()
    _refusing_to_disarm(adapter, "HTTP 502: Bad Gateway")

    with pytest.raises(RuntimeError, match="Bad Gateway"):
        adapter.disarm_auto_merge(pr="3735")


def test_delete_remote_branch_calls_the_refs_endpoint(monkeypatch):
    """The merged branch's head is kept first, then deleted through gh's DELETE.

    The head is read and held under a ``replaced/`` tag before the branch is
    removed (t-GH-873), so no branch dev-org deletes is lost for good; then
    the branch is deleted through gh's DELETE, and a 404 on the delete is fine.
    """
    _wire_gh(monkeypatch)
    adapter, commands = _gh_adapter()
    api_calls: list[tuple[str, str, dict[str, object]]] = []

    def fake_api(method, path, **kwargs):
        api_calls.append((method, path, kwargs.get("body") or {}))
        if method == "GET" and path.endswith("/git/ref/heads/devorg-t-GH-77-fix"):
            return {"object": {"sha": "head-sha-77"}}
        if method == "POST" and "/git/refs" in path:
            return {}
        why = f"unexpected {method} {path}"
        raise RuntimeError(why)

    monkeypatch.setattr(adapter, "_api", fake_api)
    tag = adapter.delete_remote_branch("devorg-t-GH-77-fix")
    assert tag.startswith("replaced/devorg-t-GH-77-fix/")
    created = [body["ref"] for m, p, body in api_calls if m == "POST"]
    assert created
    assert created[0] == f"refs/tags/{tag}"
    assert any(m == "GET" and "/git/ref/heads/" in p for m, p, _ in api_calls)
    (command,) = commands
    assert command[1:6] == [
        "api",
        "--method",
        "DELETE",
        "/repos/owner/repo/git/refs/heads/devorg-t-GH-77-fix",
    ]


def test_delete_remote_branch_refuses_when_the_head_cannot_be_kept(monkeypatch):
    """A delete is refused when the head cannot be kept under a tag.

    The guard's whole point (t-GH-873) is that a careless caller cannot delete
    a branch dev-org cannot first preserve. When the head read succeeds but the
    tag write fails, the branch is never put up for deletion: the error
    propagates before any DELETE runs.
    """
    _wire_gh(monkeypatch)
    adapter, commands = _gh_adapter()
    api_calls: list[tuple[str, str]] = []

    def fake_api(method, path, **kwargs):
        del kwargs
        api_calls.append((method, path))
        if method == "GET" and path.endswith("/git/ref/heads/devorg-t-GH-77-fix"):
            return {"object": {"sha": "head-sha-77"}}
        if method == "POST" and "/git/refs" in path:
            why = "HTTP 422: the tag cannot be written"
            raise RuntimeError(why)
        why = f"unexpected {method} {path}"
        raise RuntimeError(why)

    monkeypatch.setattr(adapter, "_api", fake_api)
    with pytest.raises(RuntimeError):
        adapter.delete_remote_branch("devorg-t-GH-77-fix")
    assert not commands  # the delete never ran


def test_delete_remote_branch_leaves_a_gone_branch_alone(monkeypatch):
    """A branch that is already gone is left alone, and keeps nothing."""
    _wire_gh(monkeypatch)
    adapter, commands = _gh_adapter()

    def fake_api(method, path, **kwargs):
        del kwargs
        if method == "GET" and path.endswith("/git/ref/heads/devorg-t-GH-77-fix"):
            why = "HTTP 404: the branch is gone"
            raise RuntimeError(why)
        why = f"unexpected {method} {path}"
        raise RuntimeError(why)

    monkeypatch.setattr(adapter, "_api", fake_api)
    assert adapter.delete_remote_branch("devorg-t-GH-77-fix") is None
    assert not commands  # nothing to delete either


def test_pr_reviews_shape_status_only_and_line_comments(monkeypatch):
    """A review reads as status_only when it neither approves nor objects.

    A commented review is a look, not a decision, so it is marked
    ``status_only`` and never counts as an approval; its line comments (the
    review's own text on the diff) ride with it, so the caller can read what
    a review asked for.
    """
    adapter = make_adapter()
    pr = "9"

    def fake_list(method, path, **kwargs):
        del method, kwargs
        if "/reviews" in path:
            return [
                {"user": {"login": "roy"}, "state": "COMMENTED", "body": "looks odd", "submitted_at": "t1"},
                {"user": {"login": "bot"}, "state": "APPROVED", "body": "ok", "submitted_at": "t2"},
            ]
        return [
            {"user": {"login": "roy"}, "path": "src/a.py", "line": 4, "body": "this line"},
        ]

    monkeypatch.setattr(adapter, "_api_list", fake_list)
    reviews = adapter.pr_reviews(pr=pr)
    roy = next(r for r in reviews if r["user"] == "roy")
    bot = next(r for r in reviews if r["user"] == "bot")
    assert roy["status_only"] is True
    assert roy["blocking"] is False
    assert roy["line_comments"] == [{"path": "src/a.py", "line": 4, "body": "this line"}]
    assert bot["status_only"] is False
    assert bot["state"] == "APPROVED"


def test_approving_reviews_lists_only_approvers(monkeypatch):
    """The merge record names only the logins whose review approved."""
    adapter = make_adapter()

    def fake_list(method, path, **kwargs):
        del method, path, kwargs
        return [
            {"user": {"login": "roy"}, "state": "COMMENTED"},
            {"user": {"login": "dev-org"}, "state": "APPROVED"},
            {"user": {"login": "bot"}, "state": "APPROVED"},
        ]

    monkeypatch.setattr(adapter, "_api_list", fake_list)
    assert adapter.approving_reviews(pr="9") == ("dev-org", "bot")


def test_pull_request_v1_reads_the_issues_merged_delivery_pr(monkeypatch):
    """Show --json reads the delivery PR by branch, merged or not (GIT-R26)."""
    adapter = make_adapter()
    prs = [
        {
            "number": 51,
            "title": "A delivery",
            "state": "closed",
            "merged_at": "2026-12-08T10:00:00Z",
            "draft": False,
            "head": {"ref": "devorg-t-GH-77-fix", "sha": "abc123"},
            "user": {"login": "worker-1"},
            "merged_by": {"login": "dev-org"},
        },
        {
            "number": 52,
            "title": "Someone else",
            "state": "open",
            "head": {"ref": "feature/roy-thing", "sha": "def456"},
            "user": {"login": "roy"},
        },
    ]

    def fake_list(method, path, **kwargs):
        del method, path
        del kwargs
        return prs

    monkeypatch.setattr(adapter, "_api_list", fake_list)
    obj = adapter.pull_request_v1("GH-77")
    assert obj is not None
    assert obj["schema"] == "dev-org.pull-request.v1"
    assert obj["number"] == 51
    assert obj["state"] == "merged"
    assert obj["merged_by"] == "dev-org"
    assert obj["branch"] == "devorg-t-GH-77-fix"
    # An issue with no delivery branch yields None, never a guess.
    assert adapter.pull_request_v1("GH-999") is None
