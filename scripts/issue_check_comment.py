#!/usr/bin/env python3
"""Comment on an issue the moment it is written, when its body breaks the grammar.

The loop only looks at the board when it next picks work, so a body that
breaks the slice grammar can sit unread and even carry the ``ready`` label
until then. This script is the write-path gate the workflow raises on every
``opened``, ``edited`` and ``labeled`` issue event: it judges the issue's own
sections with the same ``parse_body`` the ``issue-check --file`` command uses,
and then makes the board agree with that verdict.

For each grammar fault it writes one comment on that issue (or edits the
comment it wrote last time, found by a stable marker, instead of piling up a
new one each edit) and drops the ``ready`` label, because an issue whose body
fails the grammar must not be picked. Once the body follows the grammar the
marker comment is removed again and ``ready`` is left alone. A body that only
earns non-blocking notes keeps ``ready``. The script touches only the one issue
it was called for and only its ``ready`` label and its own posts, and reads its
inputs from the environment so a workflow needs no secret beyond the
repository token.

    GH_REPO=owner/repo ISSUE_NUMBER=5 ISSUE_BODY="..." ISSUE_LABELS="type:delivery,ready"
        python scripts/issue_check_comment.py

Run against a fake GitHub by replacing ``_run_gh`` with a runner that answers
``gh api`` calls; the grammar comes from the real parser either way.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

from dev_org.model.slices.slice_parser import parse_body

#: The stable marker a post by this script carries, so the next run of the
#: same issue can find and edit (or remove) its own comment instead of adding
#: a fresh one on every edit.
MARKER = "<!-- issue-check -->"

#: The label that marks an issue ready for the loop to pick a delivery from.
READY_LABEL = "ready"


def _env_required(name: str) -> str:
    """One environment variable, or a refusal naming what is missing."""
    value = os.environ.get(name, "").strip()
    if not value:
        msg = f"issue_check_comment: {name} is required"
        raise ValueError(msg)
    return value


def _body_faults(body: str) -> list[str]:
    """The grammar faults of one issue body, in the parser's own words."""
    return [fault.words for fault in parse_body(body).faults]


def _run_gh(args: list[str]) -> str:
    """Run one ``gh api`` command with the workflow token; return stdout or raise.

    The test can replace this function with a fake GitHub that answers the
    same ``gh api`` calls from a canned board.
    """
    gh = shutil.which("gh") or "gh"
    done = subprocess.run(  # noqa: S603 - gh with our own arguments
        [gh, "api", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        detail = done.stderr.strip()[-300:]
        msg = f"gh api {' '.join(args)} failed: {detail}"
        raise RuntimeError(msg)
    return done.stdout


def list_comments(repo: str, number: str) -> list[dict[str, object]]:
    """The comments already on one issue, as the API returns them."""
    out = _run_gh(["--jq", ".[]", f"/repos/{repo}/issues/{number}/comments"])
    if not out.strip():
        return []
    return [json.loads(item) for item in out.strip().splitlines()]


def post_comment(repo: str, number: str, body: str) -> int:
    """Add one comment to the issue and return its id."""
    out = _run_gh(
        ["-X", "POST", "-f", f"body={body}", "--jq", ".id", f"/repos/{repo}/issues/{number}/comments"]
    )
    _id = json.loads(out.strip())
    if not isinstance(_id, int):
        msg = "creation of the comment returned no id of type int"
        raise TypeError(msg)
    return _id


def edit_comment(repo: str, comment_id: str, body: str) -> None:
    """Replace one comment's body through the issues-comments endpoint."""
    _run_gh(["-X", "PATCH", "-f", f"body={body}", f"/repos/{repo}/issues/comments/{comment_id}"])


def delete_comment(repo: str, comment_id: str) -> None:
    """Remove one issues-comments comment."""
    _run_gh(["-X", "DELETE", f"/repos/{repo}/issues/comments/{comment_id}"])


def remove_label(repo: str, number: str, label: str) -> None:
    """Drop one label from the issue; a 404 means it is already absent."""
    _run_gh(["-X", "DELETE", f"/repos/{repo}/issues/{number}/labels/{label}"])


def _own_comment(comments: list[dict[str, object]]) -> str | None:
    """The id of the comment this script wrote on the issue before, if any.

    The marker is looked for anywhere in the body: comments now end with it,
    and older ones opened with it.
    """
    for comment in comments:
        body_of = comment.get("body", "")
        if isinstance(body_of, str) and MARKER in body_of:
            return str(comment["id"])
    return None


def comment_body(faults: list[str], *, removed_ready: bool) -> str:
    """The verdict comment in the form of BOARD-R24.

    Its first paragraph holds the whole message, every fault included, so it
    makes sense read aloud alone. The list and the way out follow, and the
    hidden marker is the last line.
    """
    count = "one fault" if len(faults) == 1 else f"{len(faults)} faults"
    summary = f"This issue cannot be picked, because its body has {count}: {'; '.join(faults)}."
    if removed_ready:
        summary += " The `ready` label was removed."
    lines = [summary, ""]
    lines += [f"- {fault}" for fault in faults]
    lines += ["", "Fix the body to follow the grammar; this comment will then be removed.", MARKER]
    return "\n".join(lines)


def main() -> int:
    """Judge one issue body and keep its board entry in step, exiting cleanly."""
    repo = _env_required("GH_REPO")
    number = _env_required("ISSUE_NUMBER")
    body = _env_required("ISSUE_BODY")
    labels = {label.strip() for label in os.environ.get("ISSUE_LABELS", "").split(",") if label.strip()}

    faults = _body_faults(body)
    own = _own_comment(list_comments(repo, number))

    if not faults:
        # The body follows the grammar (notes may stand); nothing holds the
        # issue back, so the verdict comment is removed and ``ready`` is left
        # exactly as it is.
        if own is not None:
            delete_comment(repo, own)
        return 0

    # A broken body must not be picked: drop ``ready`` when it is present and
    # say so in the comment. The comment is one post, edited in place on later
    # edits, never a new post each time.
    removed_ready = False
    if READY_LABEL in labels:
        remove_label(repo, number, READY_LABEL)
        removed_ready = True

    new_body = comment_body(faults, removed_ready=removed_ready)
    if own is not None:
        edit_comment(repo, own, new_body)
    else:
        post_comment(repo, number, new_body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
