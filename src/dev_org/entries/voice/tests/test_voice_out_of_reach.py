"""Out of reach: a restarted plug-in keeps nothing, and no answer means no fact.

VOICE-R34 fixes the assistant's words when no ``devorg_`` tool answers,
because the bridge, the hub or the plug-in cannot be reached: "I cannot
reach dev-org on your machine. Nothing was sent." It never says a fact
of dev-org it did not get, and nothing keeps a question, words or a yes
to send later: the operator asks again. A test stops the plug-in and
starts it again and checks that nothing was kept (VOICE-R18, VOICE-E27):
no code is open and the fixture's log is unchanged. The words
themselves are frozen in the instruction text of VOICE-E16, which the
frozen-surface test compares with the page.
"""

import json
import os
import pathlib
import re
import shutil
import sys
from typing import Any

import anyio
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from dev_org.entries.voice.instruction import (
    INSTRUCTION_TEXT,
    UNREACHABLE_SAY,
    words_when_no_tool_answers,
)

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"
MANIFEST = ROOT / "plugins" / "devorg" / "manifest.json"

#: The answer the operator gives to the question on issue 15 (VOICE-E5).
ANSWER_TEXT = "Use the card provider's own invoice product."


def _params(shop: pathlib.Path, state_dir: pathlib.Path) -> StdioServerParameters:
    """The server parameters the manifest gives, as the bridge starts it.

    The manifest names ``python3``; the test runs the plug-in under the
    same interpreter that runs the test, so the ``mcp`` package it needs
    is the one installed here, and the fixture is the repo's own.
    """
    manifest = json.loads(MANIFEST.read_text())
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return StdioServerParameters(
        command=sys.executable,
        args=[
            *manifest["args"],
            "--simulate",
            "--fixture",
            str(shop),
            "--state-dir",
            str(state_dir),
        ],
        env=env,
        cwd=str(ROOT),
    )


async def _step_one(params: StdioServerParameters) -> str:
    """Start the plug-in, ask the question, and return the code it handed out."""
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = await session.list_tools()
        assert len(listed.tools) == 9  # the shipped surface reaches all nine
        result = await session.call_tool("devorg_answer", {"issue": 15, "text": ANSWER_TEXT})
        assert result.is_error is False
        answer: dict[str, Any] = result.structured_content or json.loads(result.content[0].text)
        assert answer["outcome"] == "needs_yes"
        return str(answer["code"])


async def _step_two(params: StdioServerParameters, code: str) -> dict[str, Any]:
    """Start the plug-in again and spend the code of the start before it."""
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        result = await session.call_tool("devorg_answer", {"code": code})
        assert result.is_error is False
        answer: dict[str, Any] = result.structured_content or json.loads(result.content[0].text)
        return answer


def test_stopping_and_starting_the_plug_in_keeps_no_code_and_changes_no_log(tmp_path: pathlib.Path) -> None:
    """VOICE-R34: a restart keeps nothing — no code is open, the log is unchanged."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    before = (shop / "log.json").read_bytes()

    params = _params(shop, tmp_path / "state")
    code = anyio.run(lambda: _step_one(params))
    answer = anyio.run(lambda: _step_two(params, code))

    # The code of the first start is unknown to the second: nothing was kept.
    assert answer["outcome"] == "refused"
    assert answer["reason"] == "code_unknown"
    # And the fixture's log is unchanged by the whole exchange.
    assert (shop / "log.json").read_bytes() == before


def test_when_no_tool_answers_the_words_are_the_frozen_unreachable_say() -> None:
    """VOICE-R34: the frozen words, and never a fact it did not get."""
    words = words_when_no_tool_answers()
    assert words == UNREACHABLE_SAY
    assert words == "I cannot reach dev-org on your machine. Nothing was sent."
    # The words are frozen in the instruction text the assistant is given.
    assert f'"{UNREACHABLE_SAY}"' in INSTRUCTION_TEXT
    # No fact of dev-org it did not get: no number, no issue, no state.
    assert not re.search(r"[0-9]", words)
    assert "issue" not in words
