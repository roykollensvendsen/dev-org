"""Journal each ``git`` and ``sh`` a test runs, so a folder change can name its command.

The folder check compares dev-org's folders before and after each test. A
non-Python child, such as ``git`` or a shell script, may change them and exit
before the check, and then only the test was known (DEL-R38). A small wrapper
for each program sits first on the suite's ``PATH``. It runs the real program
with the same arguments and exit code, and writes one journal line: the
running test, the start and end time in nanoseconds, and the arguments
(issue #5020). Wrapper and journal live in the session's temporary folder.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

#: The programs wrapped on the suite's ``PATH``.
WRAPPED = ("git", "sh")

#: The variable that names the journal to the wrapper.
JOURNAL_ENV = "DEVORG_CHILD_COMMANDS_JOURNAL"

#: The session's journal and wrapper folder, one of each per process.
JOURNAL = Path(tempfile.gettempdir()) / f"devorg-child-commands-{os.getpid()}.tsv"
WRAP_DIR = Path(tempfile.gettempdir()) / f"devorg-child-wrap-{os.getpid()}"

_SCRIPT = """#!{shell}
start=$({date} +%s%N)
"{real}" "$@"
code=$?
end=$({date} +%s%N)
printf '%s\\t%s\\t%s\\t%s\\n' "$DEVORG_CHILD_GUARD_TEST" "$start" "$end" "{name} $*" >> "${journal_env}"
exit $code
"""

#: How far into each journal the folder check has read.
_READ_TO: dict[Path, int] = {}


def install(environ: os._Environ[str] | dict[str, str] = os.environ) -> None:
    """Write the wrappers and put their folder first on ``PATH``; skip a program not found."""
    shell, date = shutil.which("sh"), shutil.which("date")
    if shell is None or date is None:
        return
    WRAP_DIR.mkdir(parents=True, exist_ok=True)
    for name in WRAPPED:
        real = shutil.which(name)
        if real is None:
            continue
        script = WRAP_DIR / name
        text = _SCRIPT.format(shell=shell, date=date, real=real, name=name, journal_env=JOURNAL_ENV)
        script.write_text(text, encoding="utf-8")
        script.chmod(0o755)
    environ[JOURNAL_ENV] = str(JOURNAL)
    environ["PATH"] = os.pathsep.join((str(WRAP_DIR), environ.get("PATH", "")))


def since_clean(*, clean: bool, journal: Path | None = None) -> tuple[str, ...]:
    """The commands journalled since the last clean check; a clean check forgets them.

    Each reads ``<test>: <command> (<start>-<end> ns)``, in the order run.
    """
    path = journal or JOURNAL
    try:
        with path.open("rb") as handle:
            handle.seek(_READ_TO.get(path, 0))
            data = handle.read()
    except OSError:
        return ()
    if clean:
        _READ_TO[path] = _READ_TO.get(path, 0) + len(data)
        return ()
    rows = [line.split("\t", 3) for line in data.decode(errors="replace").splitlines()]
    return tuple(f"{row[0]}: {row[3]} ({row[1]}-{row[2]} ns)" for row in rows if len(row) == 4)


def end_session() -> None:
    """Remove the journal and the wrappers at the end of the session."""
    JOURNAL.unlink(missing_ok=True)
    shutil.rmtree(WRAP_DIR, ignore_errors=True)
    _READ_TO.pop(JOURNAL, None)
