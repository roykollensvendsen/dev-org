"""dev-org's delete requests reach only a label on one issue, or a branch (BOARD-R38, issue #5650).

A deleted issue, comment or label cannot be brought back. So the scan of the
product's source names what a delete request may reach, and refuses the rest:
a wrong address fails here even when nobody thought of it. The scan itself is
the one of ``test_board_forbidden_writes.py``; this file holds it to deleting.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.test_board_forbidden_writes import SRC, forbidden_calls_in

if TYPE_CHECKING:
    from pathlib import Path


def check_deletes(source: Path) -> None:
    """Fail, with each file and line, when a source under this folder deletes what it may not."""
    found = [
        where
        for path in sorted(source.rglob("*.py"))
        if "tests" not in path.relative_to(source).parts
        for where in forbidden_calls_in(path.read_text(encoding="utf-8"), str(path.relative_to(source)))
    ]
    assert not found, f"a delete request may reach only a label on one issue, or a branch: {found}"


#: Delete requests whose address is neither a label on one issue nor a branch.
OTHER_TARGETS = {
    "an issue": 'self._api("DELETE", f"/repos/{self.repo}/issues/{number}")',
    "a comment": 'self._api("DELETE", f"/repos/{self.repo}/issues/comments/{comment}")',
    "a review comment": 'self._api("DELETE", f"/repos/{self.repo}/pulls/comments/{comment}")',
    "a label of the repository": 'self._api_list("DELETE", f"/repos/{self.repo}/labels/{label}")',
    "every label on an issue": 'self._api_list("DELETE", f"/repos/{self.repo}/issues/{number}/labels")',
    "a milestone": 'self._api("DELETE", f"/repos/{self.repo}/milestones/{number}")',
    "a tag": 'self._run("api", "-X", "DELETE", f"repos/{self._repo}/git/refs/tags/{name}")',
    "the repository": 'self._run_gh(["api", "--method", "DELETE", f"/repos/{self.repo}"])',
    "an address half spelled out": 'self._api("DELETE", f"{base}/{number}")',
    "an address out of sight": 'self._api("DELETE", self.path_of(number))',
}

#: The same harm done by a ``gh`` command or a GraphQL call.
OTHER_FORMS = {
    "gh issue delete": 'self._run("issue", "delete", number, "--yes")',
    "gh issue delete as one line": 'COMMAND = "gh issue delete 7 --yes"',
    "gh label delete": 'self._run("label", "delete", name, "--yes")',
    "gh label delete as one line": 'COMMAND = "gh label delete bug --yes"',
    "GraphQL on an issue": 'QUERY = "mutation { deleteIssue(input: $input) { clientMutationId } }"',
    "GraphQL on a comment": 'QUERY = "mutation { deleteIssueComment(input: $input) { clientMutationId } }"',
    "GraphQL on a review comment": 'QUERY = "mutation { deletePullRequestReviewComment(input: $in) { id } }"',
    "GraphQL on a label": 'QUERY = "mutation { deleteLabel(input: $input) { clientMutationId } }"',
}

FORBIDDEN = OTHER_TARGETS | OTHER_FORMS

#: The kinds of delete request dev-org sends today, each in a form it uses.
ALLOWED = """\
self._api_list("DELETE", f"/repos/{self.repo}/issues/{number}/labels/{label}")
self._api("DELETE", f"/repos/{self.repo}/git/refs/heads/{branch}")
self._run("api", "-X", "DELETE", f"repos/{self._repo}/git/refs/heads/{name}")
"""


def _planted(folder: Path, text: str) -> Path:
    """A source folder that holds one made-up file with this text."""
    (folder / "adapters" / "gateway").mkdir(parents=True)
    (folder / "adapters" / "gateway" / "planted.py").write_text(text, encoding="utf-8")
    return folder


def test_the_product_deletes_only_a_label_on_an_issue_or_a_branch() -> None:
    assert (
        SRC / "adapters" / "gateway" / "github" / "pulls.py"
    ).is_file()  # the scan has the real source to read

    check_deletes(SRC)


def test_the_allowed_deletes_pass(tmp_path: Path) -> None:
    check_deletes(_planted(tmp_path, ALLOWED))


@pytest.mark.parametrize("call", FORBIDDEN.values(), ids=FORBIDDEN.keys())
def test_each_forbidden_delete_is_named_by_file_and_line(tmp_path: Path, call: str) -> None:
    with pytest.raises(AssertionError, match=r"'adapters/gateway/planted\.py:4'"):
        check_deletes(_planted(tmp_path, f"{ALLOWED}{call}\n"))
