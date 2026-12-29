"""No log store password in the source, the tests or the scripts (LOG-R30).

LOG-R30 says the log store's password is never in the source, in a test, on a
command line or in the log: dev-org reads it from ``DEVORG_PG_DSN`` or from the
owner-only file under ``~/.config/dev-org/``. This test reads every tracked
file under ``src/``, ``tests/`` and ``scripts/`` and fails on a PostgreSQL
connection string that carries a password, naming the file and the line.

A test may still need a password of its own, made up for that one test. Mark
such a line by writing the word ``fixture-password`` in a comment on the same
line, for example::

    dsn = "host=x user=u password=made-up"  # fixture-password: never a store's

Never mark the password of a real store, such as the one CI's database uses.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: The folders LOG-R30 keeps free of a store password.
SCANNED = ("src", "tests", "scripts")

#: The word that marks a made-up password on its own line.
MARKER = "fixture-password"

#: A password in a URL, between the user and the host.
_URL = re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^/\s:@]+:(?P<value>[^@\s/]+)@")

#: A password in a key=value connection string.
_KEY_VALUE = re.compile(r"\bpassword=(?P<value>[^\s'\"]+)")

#: Another libpq key, which tells a connection string from prose about passwords.
_OTHER_KEY = re.compile(r"\b(?:host|hostaddr|dbname|user|port)=")

#: Values that only stand for a password: the advice's placeholder and templates.
_PLACEHOLDER = "CHANGE-ME"


def _is_real(value: str) -> bool:
    return value != _PLACEHOLDER and not value.startswith(("{", "<", "$"))


def _key_value_password(line: str) -> bool:
    if not _OTHER_KEY.search(line):
        return False
    return any(_is_real(m.group("value")) for m in _KEY_VALUE.finditer(line))


def carries_password(line: str) -> bool:
    """Whether ``line`` holds a connection string with an unmarked password."""
    if MARKER in line:
        return False
    if any(_is_real(m.group("value")) for m in _URL.finditer(line)):
        return True
    return _key_value_password(line)


def _tracked_files() -> list[Path]:
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--", *SCANNED],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode()
    return [ROOT / name for name in listed.split("\0") if name]


def _lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError, FileNotFoundError:
        return []


def offenders() -> list[str]:
    """Every ``file:line`` under the scanned folders that carries a password."""
    found = []
    for path in _tracked_files():
        for number, line in enumerate(_lines(path), start=1):
            if carries_password(line):
                found.append(f"{path.relative_to(ROOT)}:{number}")
    return found


def test_no_store_password_in_source_tests_or_scripts() -> None:
    """LOG-R30: no tracked file under src/, tests/ or scripts/ holds a store password."""
    found = offenders()
    assert found == [], (
        "a PostgreSQL connection string with a password is written here (LOG-R30); read it from "
        f"DEVORG_PG_DSN instead, or mark a made-up one with '# {MARKER}': {found}"
    )


def test_the_scan_catches_both_spellings_of_a_password() -> None:
    """The guard is not blind: a URL and a key=value string are both found."""
    url = "postgresql://postgres:" + "hidden@localhost/devorg"
    # Joined at run time, so this file's own lines hold no password for the scan to find.
    key_value = "host=localhost user=postgres " + "password" + "=hidden"
    assert carries_password(f'DSN = "{url}"')
    assert carries_password(f'DSN = "{key_value}"')
    assert carries_password(f"psql postgres+psycopg://u:{'p'}w@db/x")


def test_a_marked_fixture_password_is_allowed() -> None:
    """A made-up password marked on its own line passes; the same line unmarked fails."""
    line = 'dsn = "host=x user=u ' + "password" + '=made-up"'
    assert carries_password(line)
    assert not carries_password(f"{line}  # {MARKER}: made up for this test")


def test_prose_and_placeholders_are_not_passwords() -> None:
    """Words about passwords, the advice's placeholder and templates are left alone."""
    assert not carries_password("the deploy uses password=hunter2 on the host")
    assert not carries_password(f'EXAMPLE = "host=localhost user=postgres password={_PLACEHOLDER}"')
    assert not carries_password('f"host={host} user={user} password={password}"')
