"""A voice tool takes an issue only by its whole number (VOICE-R36).

The operator may name an issue by its number or by a short name a ``say``
has just given, but the tools take only the number, so the plug-in never
guesses an issue the operator did not mean. These start the plug-in from
its manifest, as the bridge does, and check two things: every tool input
named ``issue`` is published as an integer, and a steer call that puts a
short name or ``#15`` where the number belongs is refused with a step
(VOICE-R33), hands out no code, and leaves the log as it was.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys
from typing import Any

import anyio
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from dev_org.entries.voice.say import split_sentences

ROOT = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT / "example" / "shop"
MANIFEST = ROOT / "plugins" / "devorg" / "manifest.json"

#: The tools that name an issue, as the voice page's table gives them.
ISSUE_TOOLS = ("devorg_needs_me", "devorg_delivery", "devorg_answer", "devorg_say")

#: Steer calls that put a word where the issue number belongs.
WORD_CALLS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("devorg_answer", {"issue": "#15", "text": "Use the card provider's own invoice product."}),
    ("devorg_answer", {"issue": "invoice provider", "text": "Use the card provider's own invoice product."}),
    ("devorg_say", {"issue": "#13", "text": "Keep the currency symbol in front of the amount."}),
    (
        "devorg_say",
        {"issue": "two-decimal prices", "text": "Keep the currency symbol in front of the amount."},
    ),
    ("devorg_say", {"issue": "13", "text": "Keep the currency symbol in front of the amount."}),
)


def _params(shop: pathlib.Path, state_dir: pathlib.Path) -> StdioServerParameters:
    """The server parameters the manifest gives, run under this interpreter."""
    manifest = json.loads(MANIFEST.read_text())
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    args = [*manifest["args"], "--simulate", "--fixture", str(shop), "--state-dir", str(state_dir)]
    return StdioServerParameters(command=sys.executable, args=args, env=env, cwd=str(ROOT))


def _copy_shop(tmp_path: pathlib.Path) -> StdioServerParameters:
    """A copy of the reference fixture and the plug-in's parameters over it."""
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURE, shop)
    return _params(shop, tmp_path / "state")


async def _listed(params: StdioServerParameters) -> dict[str, dict[str, Any]]:
    """Each listed tool's published input schema, by tool name."""
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = await session.list_tools()
        return {tool.name: tool.input_schema for tool in listed.tools}


async def _answers(params: StdioServerParameters) -> list[dict[str, Any]]:
    """The answer to each word call, in order."""
    answers: list[dict[str, Any]] = []
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        for tool, arguments in WORD_CALLS:
            result = await session.call_tool(tool, arguments)
            assert result.is_error is False, (tool, arguments)
            answers.append(result.structured_content or json.loads(result.content[0].text))
    return answers


def _types(schema: dict[str, Any]) -> set[str]:
    """The JSON types one property's schema allows."""
    if "anyOf" in schema:
        return {str(branch.get("type")) for branch in schema["anyOf"]}
    return {str(schema.get("type"))}


def _records(params: StdioServerParameters) -> dict[str, str]:
    """Every file of the fixture copy, the log and the board among them, as it reads now."""
    shop = pathlib.Path(params.args[params.args.index("--fixture") + 1])
    return {str(path): path.read_text() for path in sorted(shop.rglob("*")) if path.is_file()}


def test_every_issue_input_is_an_integer(tmp_path: pathlib.Path) -> None:
    """Every ``issue`` input the plug-in publishes is a whole number; a missing one may be null."""
    schemas = anyio.run(_listed, _copy_shop(tmp_path))
    named = {
        name: schema["properties"]["issue"]
        for name, schema in schemas.items()
        if "issue" in schema["properties"]
    }
    assert set(named) == set(ISSUE_TOOLS)
    for name, issue in named.items():
        assert _types(issue) - {"null"} == {"integer"}, (name, issue)


def test_a_name_in_place_of_a_number_is_refused(tmp_path: pathlib.Path) -> None:
    """A short name, ``13`` as text or ``#15`` is refused with a step; no code, no log line."""
    params = _copy_shop(tmp_path)
    before = _records(params)
    answers = anyio.run(_answers, params)
    for answer in answers:
        assert answer["outcome"] == "bad_input", answer
        assert answer.get("code") is None, answer
        last = split_sentences(answer["say"])[-1]
        assert last.startswith(("Which issue do you mean:", "Say the issue number")), last
    assert _records(params) == before
