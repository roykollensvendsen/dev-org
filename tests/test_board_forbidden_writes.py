"""dev-org never deletes or renames on the owner's board (BOARD-R38, issue #5622).

The board page forbids deleting an issue, a comment or a label, and renaming
a label. The scan reads every Python source under ``src/dev_org`` for a GitHub
call that would do one of them, in each form the product can send: a REST
call, a ``gh`` command and a GraphQL mutation. A ``DELETE`` may only take a
label off one issue or remove a branch; every other target is refused.

The scan reads what a call spells out. A ``DELETE`` whose path it cannot read
fails too, so moving the path out of sight does not pass.

A second proof runs one look of ``dev-org work --loop`` over a made-up GitHub
with epics on its board, and fails on any write to an epic but its text.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.board_read import reads
from dev_org.adapters.gateway.github.client import GitHubClient
from dev_org.core.merge.gate import merge_pass
from dev_org.entries.commands import work
from dev_org.entries.commands.work import loop_stop_reason, refill_wiring
from dev_org.foundation.support import gh_token
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring

if TYPE_CHECKING:
    import argparse
    import urllib.request
    from collections.abc import Iterator, Sequence

    from dev_org.core.board.loop.board_loop import BoardLoop
    from dev_org.core.merge.gate.merge_timer import MergeTimer

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "dev_org"

#: One word of a call, with the line it stands on.
Word = tuple[int, str]

#: A value the source does not spell out.
UNKNOWN = "{}"

#: The GraphQL mutations that delete an issue, a comment or a label, or change a label.
MUTATION = re.compile(r"\b(delete(Issue|IssueComment|PullRequestReviewComment|Label)|updateLabel)\b")

#: The only REST paths a DELETE may name: one label on one issue, which leaves the label itself, and a branch.
MAY_DELETE = re.compile(r"(^|/)issues/[^/]+/labels/[^/]+$|(^|/)git/refs/heads/.+$")

#: The path of one label of the repository, which a PATCH renames.
LABEL_PATH = re.compile(r"(^|/)labels/[^/]+$")

#: The ways a word names the HTTP method: alone, or glued to its ``gh api`` option.
DELETES = ("DELETE", "-XDELETE", "--method=DELETE")
CHANGES = ("PATCH", "-XPATCH", "--method=PATCH")

#: What every forbidden call holds in one form or another; a source without any is not read further.
TRACES = (
    *("DELETE", "PATCH", "--delete-last", "deleteIssue", "deletePullRequest", "deleteLabel", "updateLabel"),
    *('"delete"', "'delete'", '"edit"', "'edit'", "gh issue delete", "gh label "),
)


def _joined(node: ast.JoinedStr, names: dict[str, str]) -> str:
    """An f-string's text, with ``{}`` for each value the source does not spell out."""
    return "".join(_text(part, names) for part in node.values)


def _text(node: ast.AST, names: dict[str, str]) -> str:
    """The text an expression spells out, with ``{}`` where it does not."""
    match node:
        case ast.Constant(value=str(value)):
            return value
        case ast.JoinedStr():
            return _joined(node, names)
        case ast.FormattedValue(value=value):
            return _text(value, names)
        case ast.Name(id=name):
            return names.get(name, UNKNOWN)
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            return _text(left, names) + _text(right, names)
        case _:
            return UNKNOWN


def _assigned(tree: ast.AST) -> dict[str, str]:
    """The text of each name the source sets to a string once, so a path kept in a name is read."""
    found: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            found.setdefault(node.targets[0].id, []).append(node.value)
    return {name: _text(values[0], {}) for name, values in found.items() if len(values) == 1}


def _parts(node: ast.AST) -> list[ast.expr]:
    """The arguments of a call, or the items of a list or tuple."""
    match node:
        case ast.Call(args=args, keywords=keywords):
            return [*args, *(keyword.value for keyword in keywords)]
        case ast.List(elts=items) | ast.Tuple(elts=items):
            return items
        case _:
            return []


def _words(node: ast.AST, names: dict[str, str]) -> list[Word]:
    """Each word a call or a list holds, lists inside it included, in order."""
    words: list[Word] = []
    for part in _parts(node):
        if isinstance(part, (ast.List, ast.Tuple)):
            words += _words(part, names)
        else:
            words.append((part.lineno, _text(part, names)))
    return words


def _paths(words: list[Word]) -> list[str]:
    """The words that are a path, without the question behind them."""
    return [word.partition("?")[0] for _line, word in words if "/" in word]


def _may_not_delete(paths: list[str]) -> bool:
    """Whether a DELETE of these paths reaches past the allowed kinds, or shows no path at all."""
    return not paths or not all(MAY_DELETE.search(path) for path in paths)


def _renames(paths: list[str]) -> bool:
    """Whether a PATCH of these paths changes a label of the repository."""
    return any(LABEL_PATH.search(path) for path in paths)


def _rest_lines(words: list[Word]) -> set[int]:
    """The lines of the methods that delete past the allowed kinds or change a label."""
    paths = _paths(words)
    methods = (*(DELETES if _may_not_delete(paths) else ()), *(CHANGES if _renames(paths) else ()))
    return {line for line, word in words if word in methods}


def _gh_lines(words: list[Word]) -> set[int]:
    """The lines of ``gh`` words that delete an issue, a comment or a label, or rename a label."""
    pairs = list(pairwise(words))
    lines = {line for (_, noun), (line, verb) in pairs if noun in ("issue", "label") and verb == "delete"}
    lines |= {line for line, word in words if word == "--delete-last"}
    if any((noun, verb) == ("label", "edit") for (_, noun), (_, verb) in pairs):
        lines |= {line for line, word in words if word in ("--name", "-n") or word.startswith("--name=")}
    return lines


def _strings(tree: ast.AST) -> Iterator[Word]:
    """Each line of each string of the source, its explanations left out."""
    told = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in told:
            yield from enumerate(node.value.splitlines(), node.lineno)


def _string_lines(tree: ast.AST) -> set[int]:
    """The lines of strings that hold a forbidden mutation or a whole ``gh`` command."""
    texts = list(_strings(tree))
    lines = {line for line, text in texts if MUTATION.search(text)}
    for line, text in texts:
        if text.lstrip().startswith("gh "):
            words = [(line, word) for word in text.split()]
            lines |= _gh_lines(words) | (_rest_lines(words) if " api " in text else set())
    return lines


def forbidden_calls_in(text: str, name: str) -> list[str]:
    """Each line of one source that deletes or renames on the board, as ``name:line``."""
    if not any(trace in text for trace in TRACES):
        return []
    tree = ast.parse(text)
    names = _assigned(tree)
    lines = _string_lines(tree)
    for node in ast.walk(tree):
        words = _words(node, names)
        lines |= _rest_lines(words) | _gh_lines(words)
    return [f"{name}:{line}" for line in sorted(lines)]


def test_no_source_deletes_or_renames_on_the_board() -> None:
    sources = sorted(path for path in SRC.rglob("*.py") if "tests" not in path.relative_to(SRC).parts)
    assert len(sources) > 500

    found = [
        where
        for path in sources
        for where in forbidden_calls_in(path.read_text(encoding="utf-8"), str(path.relative_to(ROOT)))
    ]

    assert found == [], f"a source deletes or renames on the owner's board (BOARD-R38): {found}"


#: One made-up source for each forbidden call, in each form the product can send it.
FORBIDDEN = {
    "an issue by REST": 'self._api("DELETE", f"/repos/{self.repo}/issues/{number}")',
    "an issue by gh": 'run([gh, "issue", "delete", number, "--yes"])',
    "an issue by a gh line": 'COMMAND = "gh issue delete 7 --yes"',
    "an issue by GraphQL": 'QUERY = "mutation { deleteIssue(input: $input) { clientMutationId } }"',
    "a comment by REST": 'self._api("DELETE", f"/repos/{self.repo}/issues/comments/{comment}")',
    "a comment by gh api": 'run(["api", "-X", "DELETE", f"repos/{repo}/issues/comments/{comment}"])',
    "a comment by a gh api line": 'COMMAND = "gh api -X DELETE repos/o/r/issues/comments/7"',
    "a comment by gh": 'self._run("issue", "comment", number, "--delete-last")',
    "a comment by GraphQL": 'QUERY = "mutation { deleteIssueComment(input: $input) { id } }"',
    "a label by REST": 'self._api_list("DELETE", f"/repos/{self.repo}/labels/{label}")',
    "a label by urllib": 'Request(f"https://api.github.com/repos/{repo}/labels/{label}", method="DELETE")',
    "a label by gh": 'self._run("label", "delete", name, "--yes")',
    "a label by GraphQL": 'QUERY = "mutation { deleteLabel(input: $input) { clientMutationId } }"',
    "a label's name by REST": 'self._api("PATCH", f"/repos/{repo}/labels/{old}", body={"new_name": new})',
    "a label's name by gh": 'self._run("label", "edit", old, "--name", new)',
    "a label's name by GraphQL": 'QUERY = "mutation { updateLabel(input: $input) { label { id } } }"',
    "a path kept in a name": 'path = f"/repos/{repo}/issues/{number}"; self._api("DELETE", path)',
    "a path put together": 'self._api("DELETE", "/repos/" + repo + "/labels/" + label)',
    "a path out of sight": 'self._api("DELETE", self.path_of(number))',
}

#: The calls that look alike and stay allowed.
ALLOWED = '''"""Never gh issue delete here, and never deleteLabel."""
self._api_list("DELETE", f"/repos/{self.repo}/issues/{number}/labels/{label}")
self._api("DELETE", f"/repos/{self.repo}/git/refs/heads/{branch}")
self._api("PATCH", f"/repos/{self.repo}/issues/{number}", body={"body": body})
self._run("label", "create", name, "--force")
cur.execute("DELETE FROM devorg_operations WHERE operation_key = %s", (key,))
'''


@pytest.mark.parametrize("call", FORBIDDEN.values(), ids=FORBIDDEN.keys())
def test_each_forbidden_call_is_caught(call: str) -> None:
    name = "src/dev_org/adapters/gateway/planted.py"

    assert forbidden_calls_in(f"{ALLOWED}\n{call}\n", name) == [f"{name}:8"]


REPO = "owner/repo"

#: Text that breaks the size limits, so a step that forgot the epic label would act on the epic.
TITLE = "Everything a customer needs from the first page to a paid and delivered order"
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n"
    "- [ ] 1. One.\n- [ ] 2. Two.\n- [ ] 3. Three.\n- [ ] 4. Four.\n- [ ] 5. Five.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)

#: Two epics with labels the steps look for, and a slice of the same size. Nothing here can be
#: picked, so the look also runs the grooming that waits for an empty one.
EPICS = ("10", "11")
SLICE = "21"
BOARD = {
    "10": ["type:epic", "prio:1", "ready"],
    "11": ["type:epic", "prio:1", "needs:split"],
    SLICE: ["type:delivery", "prio:2"],
}

#: The ends of the REST paths that GitHub answers with a list.
LISTS = ("labels", "comments", "pulls", "issues", "files", "reviews")


@dataclass(frozen=True)
class Write:
    """One call that may write: what it reaches, and the fields it sends."""

    what: str
    fields: frozenset[str] = frozenset()

    def reaches(self, number: str) -> bool:
        """Whether the call names this issue, by its number or by GitHub's own id for it."""
        named = rf"issues/{number}\b|\b(issue|pr) [\w-]+ {number}\b|NODE_{number}\b"
        return re.search(named, self.what) is not None

    def is_text(self) -> bool:
        """Whether the call only adds a comment or keeps the body, which an epic may get."""
        return self.what.endswith("/comments") or self.fields == {"body"}


class GitHub:
    """A made-up GitHub that answers the loop's calls and keeps each one that may write."""

    def __init__(self) -> None:
        self.writes: list[Write] = []

    def issue(self, number: str) -> dict[str, object]:
        """One issue of the made-up board, as GitHub answers it."""
        labels = [{"name": label} for label in BOARD[number]]
        owner = {"login": "owner"}
        who = {"number": int(number), "node_id": f"NODE_{number}", "author": owner, "user": owner}
        return {**who, "title": TITLE, "body": BODY, "labels": labels, "state": "open"}

    def gh(self, command: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        """Answer one ``gh`` command."""
        rows: list[object] = []
        if list(command[1:3]) == ["issue", "list"]:
            rows = [self.issue(number) for number in BOARD]
        else:
            self.writes.append(Write(" ".join(command[1:])))
        return subprocess.CompletedProcess(command, 0, json.dumps(rows), "")

    def rest(self, request: urllib.request.Request) -> object:
        """Answer one REST or GraphQL call."""
        path = request.full_url.removeprefix("https://api.github.com").partition("?")[0]
        last = path.rpartition("/")[2]
        if request.get_method() != "GET":
            self._keep(request, path)
            return [] if "/labels" in path else {}
        if last in BOARD:
            return self.issue(last)
        return [] if last in LISTS else {"object": {"sha": "0" * 40}}

    def _keep(self, request: urllib.request.Request, path: str) -> None:
        """Keep one call that may write; a GraphQL call names its issue in what it sends."""
        sent = json.loads(request.data) if isinstance(request.data, bytes) else {}
        told = json.dumps(sent) if path == "/graphql" else ""
        self.writes.append(Write(f"{request.get_method()} {path}{told}", frozenset(sent)))


def _merge_then_look(args: argparse.Namespace, loop: BoardLoop, timer: MergeTimer | None) -> int:
    """The merge pass, then the look, on one thread: the timer's own thread could outlive the test."""
    assert timer is not None
    timer.run_if_due()
    return int(vars(work)["_run_loop"](args, loop))


@pytest.fixture
def github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitHub:
    """The made-up GitHub behind every call of the work command, with no engine to start."""
    made_up = GitHub()
    key = tmp_path / "app.pem"
    key.touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))  # no engine and no other program is found
    monkeypatch.setenv("GH_TOKEN", "made-up")
    monkeypatch.setattr(settings, "PEM_FILE", key)
    monkeypatch.setattr(settings, "read_key", lambda _name: "1")
    monkeypatch.setattr(reads, "gh", lambda: "gh")
    monkeypatch.setattr(gh_token, "run_gh", made_up.gh)
    monkeypatch.setattr(GitHubClient, "_run_gh", lambda _self, args: made_up.gh(["gh", *args]).stdout)
    monkeypatch.setattr(GitHubClient, "_call_once", staticmethod(made_up.rest))
    monkeypatch.setattr(GitHubClient, "installation_token", lambda _self: "made-up")
    monkeypatch.setattr(delivery_wiring, "_run_delivery", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(refill_wiring, "in_background", lambda step: step)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness-state.json")
    monkeypatch.setattr(loop_stop_reason.StopReasons, "install_signals", lambda _self: None)
    monkeypatch.setattr(work, "_run_loop_merging", _merge_then_look)
    return made_up


def _changes_on_epics(github: GitHub) -> list[Write]:
    """What one look of ``dev-org work --loop``, with every step it is built with, changes on the epics."""
    args = cli.build_parser().parse_args(["work", "--repo", REPO, "--loop", "--interval", "0"])
    args.max_cycles = 1
    work.work(args)
    on_epics = [write for write in github.writes if any(write.reaches(number) for number in EPICS)]
    return [write for write in on_epics if not write.is_text()]


def test_a_look_leaves_an_epic_alone(github: GitHub) -> None:
    changes = _changes_on_epics(github)

    assert changes == [], f"the look changed an epic (BOARD-R38): {changes}"
    # The same look labels a slice of the same size, so it did not pass by writing nothing.
    assert Write(f"POST /repos/{REPO}/issues/{SLICE}/labels", frozenset({"labels"})) in github.writes


@pytest.mark.xfail(strict=True, reason="issue #5636: the groomer takes back a stopped epic like a slice")
def test_a_look_leaves_a_stopped_epic_alone(github: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(BOARD, "11", ["type:epic", "prio:1", "stopped"])

    assert _changes_on_epics(github) == []
