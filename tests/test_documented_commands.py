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
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import pytest
import sync_help_copies as help_copies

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

#: The repository the live commands read, as the commands themselves name it.
REPO_LIVE = "roykollensvendsen/dev-org"

#: How long one documented command may take before its own test fails (issue
#: #511). The commands that read GitHub (`next`, `status`, `show`) can be slow
#: on a loaded machine, so this is generous; but it is bounded, so a command
#: that genuinely stalls fails its own test and lets the rest of the suite run
#: instead of holding it past its wall-clock limit.
COMMAND_TIMEOUT_S = 180.0


# A Unix socket's path holds at most 107 bytes, and tmux puts its socket at
# <TMUX_TMPDIR>/tmux-<uid>/default. A delivery's checks set TMPDIR deep inside
# its own work folder (t-GH-823), so under a long branch name the throwaway
# server's socket ran past the limit and `dev-org attach` failed with "File
# name too long" (15 December). tmux gets its own short folder instead: it
# holds one socket, and it is removed when the test ends.
_SOCKET_PATH_MAX = 107


def _short_tmux_dir() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(prefix="dt-", dir="/tmp")


def test_the_throwaway_tmux_socket_fits_under_a_long_scratch_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    deep = tmp_path / ("x" * 120)
    deep.mkdir()
    monkeypatch.setenv("TMPDIR", str(deep))
    tempfile.tempdir = None
    try:
        with _short_tmux_dir() as tmux_dir:
            socket = str(pathlib.Path(tmux_dir) / "tmux-4294967295" / "default")
            assert len(socket.encode()) <= _SOCKET_PATH_MAX
    finally:
        tempfile.tempdir = None


def _end_throwaway_tmux(tmux_dir: str) -> None:
    """End the tmux server a test started on its own folder's socket, if any."""
    socket = pathlib.Path(tmux_dir) / f"tmux-{os.getuid()}" / "default"
    if socket.exists() and shutil.which("tmux"):
        subprocess.run(
            ["tmux", "-S", str(socket), "kill-server"],
            capture_output=True,
            check=False,
            timeout=10,
        )


def _kill_process_group(pid: int) -> None:
    """Kill `pid`'s whole process group, ignoring a group that is already gone.

    The documented command runs through the shell, and a shell that itself
    starts a child (a `uv run` of a `dev-org check`, a curl) leaves that child
    behind when only the shell is killed. Killing the group the command owns
    (issue #511) takes every one of its children with it, so nothing a
    documented command started outlives the test to hold the suite open.
    """
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError, PermissionError:
        return


def _run(
    command: str, *, env: dict[str, str] | None = None, timeout: float = COMMAND_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    """Run one documented command, failing its own test if it runs past `timeout`.

    The command runs in a process group of its own (`start_new_session`), the
    way the project's own gate verification does. When it outruns the timeout
    the whole group is killed before the test fails with the command named, so
    a stalled command turns this test red within `timeout` seconds instead of
    hanging the suite (issue #511).

    Checks run inside a delivery inherit its attempt mark, which makes a
    deciding command such as ``approve`` refuse (DEL-R23). A page documents
    what the operator sees, so the command always runs without that mark.
    """
    env = {k: v for k, v in (os.environ if env is None else env).items() if k != "DEVORG_ATTEMPT"}
    with subprocess.Popen(
        ["sh", "-c", command],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=ROOT,
        env=env,
        start_new_session=True,
    ) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process_group(proc.pid)
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            pytest.fail(
                f"the documented command `{command}` did not finish within {timeout:g}s "
                "and stalled its test (issue #511)"
            )
        # The command is done; take any child it left running in its group
        # with it, so nothing outlives the test.
        _kill_process_group(proc.pid)
    return subprocess.CompletedProcess(command, proc.returncode, out, err)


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


def chosen(cases: list[tuple[str, str, str]], pages: str) -> list[tuple[str, str, str]]:
    """The cases on ``pages`` (space-separated), or every case when none is named.

    A text-only pull request names the pages it changed (issue #5901): on any
    other page both the code and the page are as they were on main, which ran
    every command, so only the changed pages' commands are run again.
    """
    named = set(pages.split())
    return [case for case in cases if case[0] in named] if named else cases


RUN = chosen(CASES, os.environ.get("DEVORG_DOCUMENTED_PAGES", ""))


def test_the_documentation_shows_at_least_one_command():
    """A page that stops showing its own output would otherwise pass by saying nothing."""
    assert CASES, "no ```console block anywhere; the examples were removed or mislabelled"


@pytest.mark.skipif(shutil.which("dev-org") is None, reason="the command is not installed")
@pytest.mark.parametrize(("page", "command", "expected"), RUN, ids=[c[1][:40] for c in RUN])
def test_a_documented_command_prints_what_the_page_says(  # noqa: C901, PLR0911, PLR0912, PLR0915 - one branch per command family whose live output is not deterministic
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
    # board loop at its first boundary. `dev-org check` copies the trace in
    # the config folder aside and merges it back; run against the real HOME
    # it rewrote the live loop's follow.jsonl while the loop appended to it.
    # Other commands (init, deliver, work) need the real configuration or
    # are config-free, so they keep it.
    isolated = any(
        word in command
        for word in (
            "attach",
            "tmux",
            "session",
            "steer",
            "follow",
            "interrupt",
            "stop",
            "check",
            "restart",
            "update",
            "diagnose",
            "spec-check",
        )
    )
    if isolated:
        with tempfile.TemporaryDirectory() as isolated_home, _short_tmux_dir() as tmux_dir:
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
            env = {**os.environ, "HOME": isolated_home, "TMUX_TMPDIR": tmux_dir}
            # A delivery's own sandbox sets DEVORG_*_DIR outright (they win over
            # XDG). The documented command under test must reach its own fresh
            # state folder and never the operator's (issue #216), so drop them.
            env.pop("DEVORG_STATE_DIR", None)
            env.pop("DEVORG_CONFIG_DIR", None)
            # The gates `dev-org check` runs go through uv: keep its package
            # cache where it is, so the isolated HOME does not refetch it.
            env.setdefault("UV_CACHE_DIR", str(pathlib.Path("~/.cache/uv").expanduser()))
            env.pop("TMUX", None)
            # ``restart`` never cuts a delivery: after ``stop`` it waits --
            # bounded -- for the engine sessions to drain, so on a live machine
            # its documented happy path would wait for hours and hang the suite.
            # Drive it with a small bounded timeout so it either restarts (clean
            # machine) or gives up (a delivery still running); both endings are
            # real and the page shows both. Its shape is checked below, and
            # _run's own timeout keeps the whole test bounded (issue #511).
            restart = command.startswith("dev-org restart")
            if restart and "--timeout" not in command:
                command += " --timeout 3"
            try:
                r = _run(command, env=env)
            finally:
                # The command may start its own throwaway tmux server on this
                # folder's socket; end it before the folder goes, or it lives on
                # with no socket to reach it (16 December: about 270 left behind).
                _end_throwaway_tmux(tmux_dir)
            got = (r.stdout + r.stderr).strip()
            if command == "dev-org update":
                # `update` refuses while a dev-org engine session is live, and
                # once stopped reports the installed opencode version, which
                # varies across machines. On a machine with no opencode it
                # refuses to upgrade nothing. The shape is the contract: it
                # names the refusal (a live session, or opencode absent), or it
                # names the version and what it would upgrade to.
                first = got.splitlines()[0] if got.splitlines() else ""
                assert first.startswith(
                    (
                        "error: stop first:",
                        "error: opencode is not installed",
                        "dev-org update: opencode is ",
                    )
                ), f"{page} says this prints:\n{expected}\nit prints:\n{got}"
                return
            # A third real ending: the isolated home holds no identity, so the
            # start phase refuses a hub that lacks it (DEL-R33, issue #697).
            endings = ("stopped, restarted, and ready.", "giving up", "dev-org start: the hub lacks ")
            if restart and any(ending in got for ending in endings):
                assert "dev-org restart: stop ..." in got, (
                    f"{page} says this prints:\n{expected}\nit prints:\n{got}"
                )
                return
            compare(page, command, expected, got)
        return
    r = _run(command)
    got = (r.stdout + r.stderr).strip()
    got_lines = got.splitlines()
    # `dev-org status` and `dev-org next` read the live board, so the issues
    # and counts they name are not deterministic; the shape of the view is.
    # `dev-org needs` and `dev-org places` read the same live board as
    # `status`, so their shape is the contract: the block's header first.
    if command in ("dev-org needs", "dev-org places"):
        first = got_lines[0] if got_lines else ""
        header = r"^NEEDS YOU \d+$" if command == "dev-org needs" else r"^PLACES \d+$"
        assert re.match(header, first), f"`{command}` must open with its count:\n{got}"
        if command == "dev-org places":
            assert any(line.startswith("hub ") for line in got_lines), f"`places` must name the hub:\n{got}"
        return
    if command in ("dev-org status", "dev-org next", "dev-org health"):
        first = got_lines[0] if got_lines else ""
        if command == "dev-org status":
            assert re.match(
                r"^((LOOP LOST|LOOP PAUSED|LOG DOWN|loop stopped): )?(at least )?\d+ needs? you$", first
            ), f"the overview must open with the count of what needs the operator:\n{got}"
            for block in ("RUNNING", "CHECKING", "NEXT", "TODAY", "NEEDS YOU"):
                assert any(line.startswith(f"{block} ") for line in got_lines), (
                    f"the overview must hold the {block} block:\n{got}"
                )
        elif command == "dev-org health":
            # `health` reads the live board and the durable log, so what it
            # names is not deterministic, and in CI a lost board is the shape
            # it sees; the five rows of the tilsyn's agenda are the contract.
            alarm = re.compile(r"^(BLOCKED|LOOP DOWN|HOLDING CLAIMS|SESSIONS BROKE):|\d+ need you$")
            assert alarm.match(first), f"`health` must open with the count and the first alarm:\n{got}"
            for row in ("sessions ", "next", "holds ", "chain", "last"):
                assert any(line.startswith(row) for line in got_lines), (
                    f"`health` must hold the {row.strip()} row:\n{got}"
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
    # Plain `dev-org init` maps the repository it runs in: the four file items
    # are fixed by the repo, but the check commands live in the operator's
    # settings, so the report and the exit code vary with those. The shape is
    # the contract: one line per named piece, each found or missing.
    if command == "dev-org init":
        names = ("licence", "specification", "CI workflow", "issue form", "check commands")
        for name in names:
            row = next((line for line in got_lines if line.startswith(name + ": ")), "")
            verdict = row.split(":", 1)[1].strip().split(" — ", 1)[0] if row else ""
            assert verdict in {"found", "missing"}, f"`init` must name {name} as found or missing:\n{got}"
            assert r.returncode in (0, 1), f"`init` must exit 0 or 1, not {r.returncode}:\n{got}"
        return
    # A `work --dry-run` names the next issue from the live board, so its
    # output depends on the board at that moment (and on whether the board is
    # reachable at all): the exact number/title is not deterministic. The test
    # checks the shape, not the exact text, for that command.
    if "work --dry-run" in command:
        assert got.startswith(
            (
                "dev-org work: would",
                "dev-org work: dry run — no clear eligible issue",
                "dev-org work: the next issue would be refused",
            )
        ), f"{page} says:\n{expected}\nit prints:\n{got}"
        assert "no PR opened" in got or got.rstrip().endswith("nothing was started")
        return
    # A `deliver --dry-run` makes the real start's checks on the live board
    # and hub (DEL-R34), so it may be refused; it never claims to have started.
    if "deliver" in command and "--dry-run" in command:
        assert "would" in got or "error: the board cannot be read" in got or "not on the board" in got, (
            f"{page} says:\n{expected}\nit prints:\n{got}"
        )
        assert "was refused" not in got
        return
    # `dev-org audit` reads the live board, the trace and the open pull
    # requests, so what it names is not deterministic; in CI a lost board is
    # the shape it sees. The contract is the closed set of consistency-class
    # rows, and (for a reachable board) each lasting line of findings.
    if command == "dev-org audit":
        allowed = (
            "grammar",
            "dead_hold",
            "delivered_open",
            "stale_pick",
            "reopened_dep",
            "divergence",
            "dev-org audit:",
            "error: the board cannot be read",
        )
        assert any(line.startswith(allowed) for line in got_lines), (
            f"`audit` must name each consistency class or the lost board:\n{got}"
        )
        return
    compare(page, command, expected, got)


#: The one command that rewrites a block the page copies from real output (issue #2129).
REWRITES = {"dev-org modules": "uv run python scripts/sync_documented_output.py"}


def compare(page: str, command: str, expected: str, got: str) -> None:
    """Fail when the page's copy differs, except a help copy that main's upkeep rewrites (issue #4424).

    Two pull requests that each change a command and its help copy are green
    alone and red together, so the copy is not the delivery's to keep: the
    test is skipped, naming the rewrite, and main redraws it.
    """
    if got == expected.strip():
        return
    if help_copies.is_help(command) and help_copies.rewritten_by_upkeep(page):
        pytest.skip(f"the help copy of `{command}` in {page} lags its command; main rewrites it")
    raise AssertionError(_mismatch(page, command, expected, got))


def _mismatch(page: str, command: str, expected: str, got: str) -> str:
    """Say what differs, and name the rewrite when the block has one."""
    said = f"{page} says this prints:\n{expected}\nit prints:\n{got}"
    rewrite = REWRITES.get(command)
    if rewrite:
        said += f"\nrewrite the block with `{rewrite}`"
    return said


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


def _launch_watch(env: dict) -> subprocess.Popen[str]:
    """Start the documented live view in a process the test can interrupt."""
    return subprocess.Popen(
        ["dev-org", "follow", "--watch", "60"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )


def test_ctrl_c_in_a_watch_command_ends_quietly_within_the_log_follow() -> None:
    """CLI-R42: Ctrl-C in ``follow --watch`` ends quietly, no traceback.

    ``follow --watch`` is the old name of ``log --follow`` (OD-CLI-2), so the
    interrupt now lands in the log page's follow loop. Red before the shell
    caught the interrupt (a traceback on stderr when the ^C lands during a
    blocking wait, issue #609); green after. The watch runs under an isolated
    HOME so the documented command never touches the operator's cursor or
    trace, exactly as the other follow tests do (issue #216).
    """
    with tempfile.TemporaryDirectory() as isolated_home:
        env = {
            **os.environ,
            "HOME": isolated_home,
            "XDG_STATE_HOME": str(pathlib.Path(isolated_home) / "state"),
            # Unbuffer the child so its first follow line reaches the pipe the
            # moment it is up: a pipe normally holds the stream until the
            # buffer fills or the process exits, which would hide readiness.
            "PYTHONUNBUFFERED": "1",
        }
        proc = _launch_watch(env)
        assert proc.stdout is not None
        err = ""
        try:
            # Wait for the live view's first line so the ^C lands while it
            # sleeps on the interval (the concrete bug), never during the
            # interpreter's start-up. stdout carrying data is the moment the
            # follow is up: it prints its summary the instant its first
            # refresh finishes, then sleeps. The bound is the module's own
            # command timeout (t-GH-836): a freshly spawned dev-org takes
            # that long to start and exit under the full parallel suite's
            # load, so a tighter fixed bound failed the test there while the
            # same run passed anywhere else. The assert below still names a
            # command that exits early.
            select.select([proc.stdout], [], [], COMMAND_TIMEOUT_S)
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                _out, err = proc.communicate(timeout=COMMAND_TIMEOUT_S)
            else:
                proc.communicate()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    assert "Traceback" not in err, f"an interrupted follow printed a traceback:\n{err}"
    assert "KeyboardInterrupt" not in err


def test_a_documented_command_past_its_timeout_fails_its_own_test_without_hanging() -> None:
    """#511 AC: a command that runs past the timeout turns its test red early.

    The concrete bug was a documented command spending over ten minutes on a
    GitHub call, none of the subprocess calls carrying a timeout, and the suite
    hitting its wall-clock limit without finishing. This pins the behaviour the
    acceptance asks for: a command that outruns the timeout fails within the
    timeout, names the command, and does not hold the suite. A short timeout on
    a command that sleeps far past it is the cheapest command that would have
    hung before.
    """
    started = time.monotonic()
    with pytest.raises(pytest.fail.Exception, match=r"`sleep 30` did not finish within 1"):
        _run("sleep 30", timeout=1)
    elapsed = time.monotonic() - started
    # It must fail within the timeout, not after the command finishes.
    assert elapsed < 10, f"a timed-out command must fail promptly, took {elapsed:.1f}s"


def test_follow_shows_the_log_page_and_never_the_durable_banner() -> None:
    """``dev-org follow`` is the old name of ``log`` (OD-CLI-2, CLI-R33).

    With no durable log the old ``follow`` opened with a degradation banner;
    now it is the log page, so it reads the log store and never announces a
    durable-log problem — that concern is a follow's own slice, out of scope
    here. Driving it one-shot through a ``--until`` filter (so it does not
    block following) must show the log page's own empty answer instead.
    """
    with tempfile.TemporaryDirectory() as isolated:
        home = pathlib.Path(isolated)
        (home / ".config" / "dev-org").mkdir(parents=True)
        env = {
            **os.environ,
            "HOME": str(home),
            "DEVORG_CONFIG_DIR": str(home / ".config" / "dev-org"),
            # The log store follows the log setting, never the inherited
            # DEVORG_STATE_DIR of the running delivery; point it at a fresh
            # place of this test's own so the empty answer is deterministic.
            "DEVORG_LOG_DIR": str(home / "log"),
        }
        env.pop("TMUX", None)
        r = subprocess.run(
            ["sh", "-c", "dev-org follow --until 2026-12-11T00:00"],
            capture_output=True,
            text=True,
            cwd=ROOT,
            env=env,
            check=False,
        )
        out = (r.stdout + r.stderr).strip()
        assert '"follow" is now "log"' in out, f"the old name must warn its alias:\n{out}"
        # The durable log and its banner are no longer what ``follow`` reads.
        assert "degraded:" not in out
        assert "durable log (PostgreSQL)" not in out
        # The log page answers the empty store with its own empty line.
        assert "no events yet" in out or "no events for" in out


_COPY = "usage: dev-org graph [-h]"
_PRINTED = "usage: dev-org graph [-h] [--json]"


def test_a_help_copy_that_lags_its_command_skips_and_does_not_fail_the_delivery() -> None:
    """Criterion 2 of issue #4424: a stale help copy is main's to rewrite, so it never fails a delivery."""
    with pytest.raises(pytest.skip.Exception, match="main rewrites it"):
        compare("docs/views-as-json.md", "dev-org graph --help", _COPY, _PRINTED)
    compare("docs/views-as-json.md", "dev-org graph --help", _PRINTED, _PRINTED)


def test_any_other_copy_that_differs_still_fails() -> None:
    """Only a help copy main rewrites is spared: other output, and the owner's pages, still fail."""
    with pytest.raises(AssertionError, match="it prints"):
        compare("docs/views-as-json.md", "dev-org graph", _COPY, _PRINTED)
    with pytest.raises(AssertionError, match="it prints"):
        compare("spec/surfaces/command-line.md", "dev-org say --help", _COPY, _PRINTED)
