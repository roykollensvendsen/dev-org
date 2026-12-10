"""Run the commands the documentation shows, and compare what they print.

The maintained plugins for testing markdown run a block and check that it
exited zero; none of them compares the output a document puts in front of a
reader, which is the part that goes wrong silently. This extractor is forty
lines and has no dependency, so it is written here rather than reached for.

A block fenced as ``console`` is run. Lines beginning ``$ `` are commands, and
everything until the next command is what the document says they print.

There is no silent way out. A block that looks like commands and is not
fenced ``console`` must carry ``<!-- not run: <reason> -->`` on the line
above, or the suite fails; choosing a different fence is otherwise an opt-out
nobody sees. Every verb the command has must appear in at least one block that
is run, so a verb cannot be added without a worked example.
"""

import os
import pathlib
import re
import shutil
import subprocess
import tempfile

import pytest

from dev_org.cli import COMMANDS

ROOT = pathlib.Path(__file__).parent.parent
# Every page, found rather than listed: a hand-kept list is a page's way out.
# evidence/ and references/ hold material quoted from elsewhere, not this
# project's own claims, so their examples are nobody here's to run.
SKIP = ("evidence", "references", ".venv", "node_modules")
LOOKS_LIKE_A_COMMAND = re.compile(
    r"^\s*\$?\s*(dev-org|uv |git |pytest|python|committed|ruff|mypy)\b", re.MULTILINE
)
NOT_RUN = re.compile(r"<!--\s*not run:\s*(.+?)\s*-->\s*$")
# A documented command that cannot print what its page says without an
# outside tool, and the tool it needs. `ready-check` reads the issue through
# gh; `tmux --apply` asks the tmux server which sessions exist. Plain
# `dev-org tmux` only prints the view and starts nothing, so it is not here.
# Where the tool is absent the example is skipped by name instead of failing
# (issue #355). The skip says nothing about how the command behaves there:
# without tmux, `tmux --apply` ends in a traceback where `ready-check` says
# plainly that gh is not installed.
NEEDS_TOOL = (("dev-org ready-check", "gh"), ("dev-org tmux --apply", "tmux"))

#: The lifecycle dry-run commands (t-GH-531) report a state that depends on the
#: machine's live rig (a delivery/engine session in flight or a clean stop), so
#: their exact text is not deterministic; the shape — that the phase names what
#: it would do and that nothing was changed — is. They must pass alike on a
#: live rig and a clean one.
_LIFECYCLE_DRY_RUN = {
    "dev-org stop --dry-run",
    "dev-org update --dry-run",
    "dev-org start --dry-run",
    "dev-org restart --dry-run",
    "dev-org restart --update --dry-run",
}


def _shape_lifecycle_dry_run(command: str, got: str) -> bool:
    """Assert a lifecycle dry-run's shape; return True when handled.

    The exact text depends on the live rig; what must hold everywhere is that
    the command names the phase and says nothing was changed.
    """
    if command not in _LIFECYCLE_DRY_RUN:
        return False
    assert "dry run" in got, f"the dry-run line must say it is a dry run:\n{got}"
    assert "nothing changed" in got or "nothing was changed" in got, (
        f"the dry-run line must say nothing was changed:\n{got}"
    )
    return True


#: The repository the live commands read, as the commands themselves name it.
REPO_LIVE = "roykollensvendsen/dev-org"


def pages() -> list[pathlib.Path]:
    """Every Markdown page that could carry a command, found by walking."""
    return sorted(
        p for p in ROOT.rglob("*.md") if not any(part in SKIP or part.startswith(".venv") for part in p.parts)
    )


def examples() -> list[tuple[str, str, str]]:
    """Every documented command, with the page it is on and what it should print."""
    found = []
    for page in pages():
        name = str(page.relative_to(ROOT))
        text = page.read_text()
        for block in _console_blocks(text):
            command, expected = None, []
            for line in block.splitlines():
                if line.startswith("$ "):
                    if command is not None:
                        found.append((name, command, "\n".join(expected)))
                    command, expected = line[2:], []
                elif command is not None:
                    expected.append(line)
            if command is not None:
                found.append((name, command, "\n".join(expected)))
    return found


def _console_blocks(text: str) -> list[str]:
    blocks, inside, current = [], False, []
    for line in text.splitlines():
        if line.startswith("```console"):
            inside, current = True, []
        elif line.startswith("```") and inside:
            inside = False
            blocks.append("\n".join(current))
        elif inside:
            current.append(line)
    return blocks


CASES = examples()


def test_the_documentation_shows_at_least_one_command():
    """A page that stops showing its own output would otherwise pass by saying nothing."""
    assert CASES, "no ```console block anywhere; the examples were removed or mislabelled"


@pytest.mark.skipif(shutil.which("dev-org") is None, reason="the command is not installed")
@pytest.mark.parametrize(("page", "command", "expected"), CASES, ids=[c[1][:40] for c in CASES])
def test_a_documented_command_prints_what_the_page_says(  # noqa: C901, PLR0912 - one branch per command family whose live output is not deterministic
    page: str, command: str, expected: str
):
    for prefix, tool in NEEDS_TOOL:
        if command.startswith(prefix) and shutil.which(tool) is None:
            pytest.skip(f"{tool} is not installed, and `{command}` needs it")
    # Run with an isolated HOME so trace/config state from prior runs (the
    # overnight deliveries, a previous test) cannot leak in: the documented
    # output must be deterministic, not depend on what ~/.config/dev-org holds
    # (issue #216).
    # Commands that read or write the persistent trace/config state (tmux,
    # follow, session, steer, interrupt) must not see state from prior runs
    # (the overnight deliveries, a previous test) or leak it into the next
    # one: run them with an isolated HOME so the documented output is
    # deterministic (issue #216). `dev-org interrupt` writes the loop-stop
    # marker, and a marker left in the real HOME would stop the next test's
    # board loop at its first boundary. Other commands (check, init, deliver,
    # work) need the real configuration or are config-free, so they keep it.
    isolated = any(word in command for word in ("tmux", "session", "steer", "follow", "interrupt", "stop"))
    if isolated:
        with tempfile.TemporaryDirectory() as isolated_home:
            # `dev-org tmux` talks to the tmux server on the default socket
            # (/tmp/tmux-<uid>/default), which is shared by every process of
            # this user — including the operator's own tmux and a live
            # delivery loop. Isolating HOME alone does not move that socket,
            # so the documented output would depend on whatever sessions are
            # in flight and the test would flake (or, worse, tempt a worker to
            # kill the shared server to make it green). Point TMUX_TMPDIR at
            # the isolated directory so the command reaches its own throwaway
            # server and never the operator's (issue #329 follow-up).
            # TMUX is set in any shell that itself runs inside tmux, and it
            # names that server's socket, which tmux prefers over TMUX_TMPDIR.
            # Left in place it would send `tmux --apply` back to the shared
            # server, where it removes the sessions of deliveries in flight.
            env = {**os.environ, "HOME": isolated_home, "TMUX_TMPDIR": isolated_home}
            env.pop("TMUX", None)
            r = subprocess.run(  # noqa: S602 - the documented command under test
                command, shell=True, capture_output=True, text=True, cwd=ROOT, env=env, check=False
            )
            got = (r.stdout + r.stderr).strip()
            if not _shape_lifecycle_dry_run(command, got):
                assert got == expected.strip(), f"{page} says this prints:\n{expected}\nit prints:\n{got}"
        return
    r = subprocess.run(command, shell=True, capture_output=True, text=True, cwd=ROOT, check=False)  # noqa: S602
    got = (r.stdout + r.stderr).strip()
    got_lines = got.splitlines()
    # `dev-org status` and `dev-org next` read the live board, so the issues
    # and counts they name are not deterministic; the shape of the view is.
    if command in ("dev-org status", "dev-org next"):
        first = got_lines[0] if got_lines else ""
        if command == "dev-org status":
            assert re.match(
                r"^((LOOP LOST|LOOP PAUSED|LOG DOWN|loop stopped): )?(at least )?\d+ needs? you$", first
            ), f"the overview must open with the count of what needs the operator:\n{got}"
            for block in ("RUNNING", "CHECKING", "NEXT", "TODAY", "NEEDS YOU"):
                assert any(line.startswith(f"{block} ") for line in got_lines), (
                    f"the overview must hold the {block} block:\n{got}"
                )
        else:
            # A board that cannot be reached is an answer of its own: `next`
            # prints the error and exits 3, the way every command does when a
            # source is lost. CI runs without a GitHub token, so the lost
            # board is the shape CI sees; the unit tests pin the behaviour.
            allowed = (
                "next is #",
                "nothing is ready",
                "no open issues",
                "error: the board cannot be read",
            )
            assert first.startswith(allowed), (
                f"`next` must name the pick, say there is none, or name the lost board:\n{got}"
            )
        return
    # `dev-org show`, `dev-org transcript` and `dev-org doctor` read the live
    # board, the engine's store and the hub, so what they name is not
    # deterministic; the shape of the view is. CI runs without a GitHub
    # token, so a lost board is the shape CI sees for the two issue readers,
    # and doctor's own rows are the findings CI's hub earns.
    if command.startswith(("dev-org show ", "dev-org transcript ")):
        number = next((tok for tok in command.split() if tok.isdigit()), "")
        first = got_lines[0] if got_lines else ""
        is_local_repo = "--repo local:" in command
        allowed = (
            f"error: {REPO_LIVE} has no issue #{number}",
            f"error: #{number} does not exist",
            "error: the board cannot be read",
            "no transcript for #",
        )
        assert re.match(r"^\S?\s?#" + number + r"(\s|$)", first) or first.startswith(allowed), (
            f"`{command}` must show the issue, say there is no transcript, or name the lost board:\n{got}"
        )
        if not is_local_repo and re.match(r"^\S?\s?#" + number + r"(\s|$)", first):
            assert any(line.startswith("state") for line in got_lines) or command.startswith(
                "dev-org transcript"
            ), f"`{command}` must hold its rows:\n{got}"
        return
    if command == "dev-org doctor":
        first = got_lines[0] if got_lines else ""
        assert re.match(r"^(all 14 in place|\d+ of 14 missing: .+)(, \d+ notes?)?$", first), (
            f"`doctor` must open with the count of the 14 checks:\n{got}"
        )
        for row in ("program", "folders", "git", "isolation", "loop", "leftovers"):
            assert any(line.startswith(f"  {row}") for line in got_lines), (
                f"`doctor` must hold the {row} row:\n{got}"
            )
        assert any(line.startswith("generation ") for line in got_lines), (
            f"`doctor` must end with the generation lines:\n{got}"
        )
        return
    # A `work --dry-run` names the next issue from the live board, so its
    # output depends on the board at that moment (and on whether the board is
    # reachable at all): the exact number/title is not deterministic. The test
    # checks the shape, not the exact text, for that command.
    if "work --dry-run" in command:
        assert got.startswith(("dev-org work: would", "dev-org work: dry run — no clear eligible issue")), (
            f"{page} says:\n{expected}\nit prints:\n{got}"
        )
        assert "no PR opened" in got
        return
    # The lifecycle dry-run commands (t-GH-531) report a state that depends on
    # the machine's live rig; the shape is what is deterministic, so the helper
    # asserts it and says it was handled.
    if _shape_lifecycle_dry_run(command, got):
        return
    assert got == expected.strip(), f"{page} says this prints:\n{expected}\nit prints:\n{got}"


def test_no_block_of_commands_escapes_by_choosing_another_fence():
    """A block that looks like commands is run, or says in the document why it is not."""
    escaped = []
    for page in pages():
        text = page.read_text()
        for match in re.finditer(r"^```(\w*)\n(.*?)^```", text, re.DOTALL | re.MULTILINE):
            fence, body = match.group(1), match.group(2)
            if fence == "console" or not LOOKS_LIKE_A_COMMAND.search(body):
                continue
            before = text[: match.start()].splitlines()
            preceding = next((x for x in reversed(before) if x.strip()), "")
            if not NOT_RUN.search(preceding):
                first = next((x for x in body.splitlines() if x.strip()), "")
                escaped.append(f"{page.relative_to(ROOT)}: {first.strip()[:50]}")
    assert not escaped, "fence these console and let them run, or say why they cannot:\n" + "\n".join(escaped)


def test_every_verb_the_command_has_appears_in_a_worked_example():
    """A verb added without one would be documented only by its own help text.

    Delete this test for a project that is not a command-line tool.
    """
    documented = " ".join(command for _, command, _ in CASES)
    missing = [v for v in COMMANDS if f"dev-org {v}" not in documented and f" {v} " not in documented]
    assert not missing, f"no run example uses: {', '.join(missing)}"
