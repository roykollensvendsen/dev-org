"""Keep the test suite away from the operator's GitHub (issue #4809).

A test that forgets to patch the gateway and runs ``gh`` for real reads or
writes the live board under the operator's identity (DEL-R38). The audit hook
``refuse_real_github`` refuses, at the moment a process starts, a ``gh`` that
does not live under the suite's temporary folder, and a ``git push``/``fetch``/
``pull`` whose remote is on ``github.com``. Each refusal is kept with the test
that made it, so ``conftest.py`` fails that test even when the code under test
swallowed the error.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

#: The git subcommands that talk to a remote.
_NETWORK_GIT = ("push", "fetch", "pull")

#: The shells whose ``-c`` string is read as the command it runs.
_SHELLS = ("sh", "bash", "dash", "zsh")

#: The test running now, named by ``conftest.py`` at each test's setup.
_CURRENT: list[str] = [""]

#: Each refusal as (test, command), until the test's check takes it.
_REFUSED: list[tuple[str, str]] = []


#: The operator's explicit go for a test that reads the real GitHub on purpose.
LIVE_GITHUB_ENV = "DEVORG_LIVE_GITHUB"


def live_github_allowed() -> bool:
    """Whether the operator set ``DEVORG_LIVE_GITHUB=1`` for this run."""
    return os.environ.get(LIVE_GITHUB_ENV) == "1"


def set_current_test(nodeid: str) -> None:
    """Name the running test, so a refusal is attributed to it."""
    _CURRENT[0] = nodeid


def take_refusals(nodeid: str) -> list[str]:
    """The commands refused while ``nodeid`` ran, removed from the record."""
    mine = [command for test, command in _REFUSED if test == nodeid]
    _REFUSED[:] = [entry for entry in _REFUSED if entry[0] != nodeid]
    return mine


def _words(args: object) -> list[str]:
    """The started command as words, reading through a ``sh -c`` wrapper."""
    if isinstance(args, (str, bytes, os.PathLike)):
        words = shlex.split(os.fsdecode(args))
    elif isinstance(args, Sequence):
        words = [os.fsdecode(a) for a in args]
    else:
        return []
    if len(words) >= 3 and Path(words[0]).name in _SHELLS and words[1] == "-c":
        return _shell_words(words[2])
    return words


def _shell_words(line: str) -> list[str]:
    try:
        return shlex.split(line)
    except ValueError:
        return line.split()


def _under_tmp(path: str) -> bool:
    return Path(path).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())


def is_real_gh(words: list[str], env: Mapping[str, str] | None) -> bool:
    """Whether the command is a ``gh`` that is not a fake under the temporary folder."""
    if not words or Path(words[0]).name != "gh":
        return False
    search = (os.environ if env is None else env).get("PATH")
    found = shutil.which(words[0], path=search)
    return found is None or not _under_tmp(found)


def _git_parts(words: list[str]) -> tuple[str | None, list[str]]:
    """The folder a ``git`` call runs in (``-C``) and the words after its options."""
    folder: str | None = None
    rest = words[1:]
    while rest and rest[0].startswith("-"):
        if rest[0] == "-C" and len(rest) > 1:
            folder = rest[1]
            rest = rest[2:]
            continue
        rest = rest[2:] if rest[0] == "-c" else rest[1:]
    return folder, rest


def _remote_url(name: str, folder: str | None) -> str:
    """The URL a remote name points to, or the name itself when it is already one."""
    if "/" in name or ":" in name:
        return name
    command = ["git", "remote", "get-url", name]
    if folder:
        command[1:1] = ["-C", folder]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except OSError:
        return ""
    except subprocess.SubprocessError:
        return ""
    return done.stdout.strip()


def is_github_git(words: list[str], cwd: str | None) -> bool:
    """Whether the command is a ``git push``/``fetch``/``pull`` to a ``github.com`` remote."""
    if not words or Path(words[0]).name != "git":
        return False
    folder, rest = _git_parts(words)
    if not rest or rest[0] not in _NETWORK_GIT:
        return False
    if any("github.com" in word for word in rest):
        return True
    targets = [word for word in rest[1:] if not word.startswith("-")]
    name = targets[0] if targets else "origin"
    return "github.com" in _remote_url(name, folder or cwd)


def refused_command(args: object, cwd: object, env: object) -> str | None:
    """The command line when it would reach the real GitHub, else None."""
    words = _words(args)
    folder = os.fsdecode(cwd) if isinstance(cwd, (str, bytes, os.PathLike)) else None
    mapping = env if isinstance(env, Mapping) else None
    if is_real_gh(words, mapping) or is_github_git(words, folder):
        return " ".join(words)
    return None


def refuse_real_github(event: str, hook_args: tuple[object, ...]) -> None:
    """Audit hook: refuse a started process that would reach the real GitHub."""
    if event != "subprocess.Popen" or len(hook_args) < 4 or live_github_allowed():
        return
    _executable, args, cwd, env = hook_args[:4]
    line = refused_command(args, cwd, env)
    if line is None:
        return
    _REFUSED.append((_CURRENT[0], line))
    message = (
        f"the test {_CURRENT[0] or '(outside a test)'} ran `{line}`, which would reach the "
        "operator's GitHub; patch the gateway, or use a fake gh script in tmp_path "
        "put first on the test's PATH instead"
    )
    raise PermissionError(message)
