"""The README's first screen tells a newcomer the truth and the way in (issue #281).

The opening once said the system was not implemented while dev-org delivered
its own issues every night, and the steps from a fresh clone to a first dry
run sat hundreds of lines down. These tests pin the opening, the stack it
names, and the place and form of the newcomer steps.
"""

import pathlib
import re

ROOT = pathlib.Path(__file__).parent.parent
README = (ROOT / "README.md").read_text()
NOT_RUN = re.compile(r"<!--\s*not run:\s*(.+?)\s*-->\s*$")
NEWCOMER_STEPS = (
    "git clone",
    "uv sync",
    "uv run dev-org check",
    "uv run dev-org work --dry-run",
)


def _section(title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## )", README, re.DOTALL | re.MULTILINE)
    assert match, f"the README has no section '## {title}'"
    return match.group(1)


def _opening() -> str:
    return README.split("\n## ", 1)[0]


def test_the_opening_and_development_section_say_what_dev_org_does_today() -> None:
    # The section's own prose, before its first worked example: later
    # paragraphs rightly say a single verb such as `init` is not built yet.
    text = _opening() + _section("Development").split("```", 1)[0]
    assert "not implemented" not in text
    assert "scaffolding" not in text
    for claim in ("Python 3.14", "PostgreSQL", "OpenCode", "Claude Code", "Codex"):
        assert claim in text, f"the opening or Development section must name {claim}"


def test_the_newcomer_steps_come_right_after_the_opening() -> None:
    headings = re.findall(r"^## (.+)$", README, re.MULTILINE)
    assert headings[0] == "From a fresh clone to a first dry run"
    section = _section("From a fresh clone to a first dry run")
    positions = [section.find(step) for step in NEWCOMER_STEPS]
    assert all(p >= 0 for p in positions), f"missing a step: {NEWCOMER_STEPS}"
    assert positions == sorted(positions), "the steps must stand in order"
    assert README.find("uv run dev-org work --dry-run") < README.find("```console")


def test_the_newcomer_steps_are_run_or_say_why_not() -> None:
    section = _section("From a fresh clone to a first dry run")
    match = re.search(r"^```(\w*)\n(.*?)^```", section, re.DOTALL | re.MULTILINE)
    assert match, "the steps must stand in a fenced block"
    if match.group(1) != "console":
        before = section[: match.start()].splitlines()
        preceding = next(line for line in reversed(before) if line.strip())
        assert NOT_RUN.search(preceding), "a block that is not run must say why on the line above"
    # The two steps the block cannot run itself are run elsewhere on the page.
    assert "\n$ dev-org check\n" in README
    assert "\n$ dev-org work --dry-run\n" in README
