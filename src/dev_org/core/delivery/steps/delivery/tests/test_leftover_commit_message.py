"""dev-org's own commit of leftover work reads as the specification's page (issue #6301).

GIT-R8 says that work an engine left uncommitted is committed under the fixed
message of GIT-E10, and GIT-R4 makes that the one message dev-org writes
itself. These tests run the runner's own ``deliver`` with the scripted engine
on a real git copy with a bare origin, and compare the pushed commit with the
example on the page itself, so the code and the page cannot drift apart.
"""

from __future__ import annotations

import pathlib
import re
from typing import Any, cast

from tests.test_scenario_uncommitted import ISSUE, _case

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.steps.delivery.messages import TRAILER_KEYS, trailer_keys
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _Gateway
from dev_org.core.delivery.steps.delivery.tests.test_uncommitted_work_kept import _git, _project, _runner

#: The page that holds GIT-R8 and its example GIT-E10.
PAGE = pathlib.Path(__file__).resolve().parents[7] / "spec/surfaces/commits-and-pull-requests.md"
#: The fixed opening of the leftover commit's subject (GIT-E10).
LEFTOVER = "chore: Keep unfinished work on "
#: What the page's example names, and what the practice delivery has in its place.
#: GIT-R8 lets only the reason, numbers, slug and paths change.
CHANGED_PARTS = {
    "ran out of its 30 minutes": "ended in time",
    "issue #16": "issue #5250",
    "orders export": "even",
    "shop/export.py": "parity.py",
    "tests/test_export.py": "tests/test_parity.py",
}
#: The line in the practice issue that makes the scripted engine leave its work uncommitted.
_UNCOMMITTED_LINE = re.compile(r"^\s*Scripted:\s*uncommitted\s*$", re.IGNORECASE | re.MULTILINE)
#: The scripted engine commits under the issue's title, so here the title is a whole commit message.
_ENGINE_MESSAGE = (
    "feat: Tell whether a number is even\n\n"
    "Nothing could say whether a number was even. Now one function does,\n"
    "and a test shows it for a few numbers."
)


def _page_example() -> str:
    """The text block of Example GIT-E10, as the page writes it."""
    page = PAGE.read_text(encoding="utf-8")
    after = page.split("**Example GIT-E10.**", 1)[1]
    return after.split("```text\n", 1)[1].split("```", 1)[0]


def _without_trailers(message: str) -> str:
    """A message up to its trailer block, which GIT-R7 fills from dev-org's record."""
    return message.rstrip("\n").rsplit("\n\n", 1)[0]


def _expected_text() -> str:
    """GIT-E10's subject and body, with the practice delivery's reason, numbers, slug and paths."""
    text = _without_trailers(_page_example())
    for page_word, delivery_word in CHANGED_PARTS.items():
        text = text.replace(page_word, delivery_word)
    return text


def _pushed_messages(tmp_path: pathlib.Path, branch: str) -> list[str]:
    """The full message of every commit the delivery pushed, oldest first."""
    origin = tmp_path / "origin.git"
    _, shas = _git(origin, "rev-list", "--reverse", f"main..{branch}")
    return [_git(origin, "log", "-1", "--format=%B", sha)[1] for sha in shas.split()]


def _leftover_messages(messages: list[str]) -> list[str]:
    """The messages among ``messages`` that are dev-org's own leftover commit."""
    return [message for message in messages if message.startswith(LEFTOVER)]


def _delivered_leftover(tmp_path: pathlib.Path) -> str:
    """The one leftover commit message of a scripted attempt that left its change uncommitted."""
    _project(tmp_path)
    result = _runner(tmp_path, ScriptedEngine()).deliver(external_id=ISSUE)
    [message] = _leftover_messages(_pushed_messages(tmp_path, str(result["branch"])))
    return message


class _CommittingBoard(_Gateway):
    """The practice issue without its ``Scripted: uncommitted`` line, so the engine commits its work."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The practice issue's title and the body that asks for a committed change."""
        body = _UNCOMMITTED_LINE.sub("", _case().body)
        return super().read_issue(external_id) | {"title": _ENGINE_MESSAGE, "body": body}


def test_leftover_commit_carries_the_git_e10_message_word_for_word(tmp_path: pathlib.Path) -> None:
    """AC1: the commit dev-org makes of the engine's leftover work reads as GIT-E10, word for word."""
    message = _delivered_leftover(tmp_path)

    assert _without_trailers(message) == _expected_text()


def test_leftover_commit_ends_with_the_git_r7_trailers_in_order(tmp_path: pathlib.Path) -> None:
    """AC2: the same commit ends with the trailers of GIT-R7, each once and in their order."""
    message = _delivered_leftover(tmp_path)

    assert trailer_keys(message) == list(TRAILER_KEYS)
    assert trailer_keys(_page_example()) == list(TRAILER_KEYS), "the page's example lost its trailers"
    assert message.rstrip("\n").rsplit("\n\n", 1)[1].startswith("Issue: #5250\n")


def test_an_attempt_that_committed_everything_gets_no_leftover_commit(tmp_path: pathlib.Path) -> None:
    """AC3: when the engine leaves nothing uncommitted, dev-org writes no commit of its own."""
    _project(tmp_path)
    runner = _runner(tmp_path, ScriptedEngine())
    runner.gateway = cast("Any", _CommittingBoard())

    result = runner.deliver(external_id=ISSUE)

    messages = _pushed_messages(tmp_path, str(result["branch"]))
    assert messages, "the engine's own commit was not pushed"
    assert _leftover_messages(messages) == []
