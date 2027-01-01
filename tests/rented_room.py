"""A rented machine played by a folder, where the real setup script runs (issue #2897)."""

from __future__ import annotations

import re
import shutil
import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.agents.sandbox import room as sandbox_room
from dev_org.adapters.machines.providers.sandbox_io import ExecResult

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Sequence

#: The system's own programs the setup script may use here; nothing else is on its path.
SYSTEM = (
    "bash",
    "cat",
    "chmod",
    "cp",
    "env",
    "find",
    "git",
    "mkdir",
    "python3",
    "rm",
    "sed",
    "sh",
    "tail",
    "tr",
)
#: What only root, a network or time could do, played by a line of shell.
PLAYED = {
    "id": "exit 0",
    "runuser": 'shift 3; exec "$@"',
    "install": "exec cp in.bundle mandate.md home/",
    "setsid": "exit 0",
    "sleep": "exit 0",
    "getent": "exit 0",
    "timeout": 'case "$*" in */dev/tcp/*) exit 0 ;; esac; shift; exec "$@"',
}
#: An installer that says what a real one says, and leaves no program.
BROKEN = r"""printf '######  60.0%%\r###### 100.0%%\n' >&2
printf '\033[0;31mno space left on the disk\033[0m\n\n' >&2
exit 4"""
MAKES_A_COMMIT = """[ "$1" = --version ] && exit 0
echo made >made.txt && git add made.txt && git commit --quiet -m "docs: Record the work the machine made"
"""


class RentedRoom:
    """A rented machine played by a folder, where the real setup script runs."""

    def __init__(self, folder: pathlib.Path) -> None:
        self.folder, self.bin, self.home = folder, folder / "bin", folder / "home"
        self.shared = folder / "shared"
        self.exit_codes: list[int] = []
        for made in (folder, self.bin, self.home, self.shared):
            made.mkdir()
        for name in SYSTEM:
            found = shutil.which(name)
            assert found, name
            (self.bin / name).symlink_to(found)
        fetch = f'for url; do :; done; echo "$url" >>{folder}/fetched; exec cat "{folder}/${{url##*/}}"'
        for name, line in {**PLAYED, "curl": fetch}.items():
            self._program(self.bin / name, line)
        self.installer("install", ".opencode/bin/opencode", MAKES_A_COMMIT)
        self.installer("install.sh", ".local/bin/uv", "exit 0")

    def _program(self, path: pathlib.Path, text: str) -> None:
        path.unlink(missing_ok=True)  # it may be a link to the system's own program, never to be written
        path.write_text(f"#!/bin/sh\n{text}\n")
        path.chmod(0o755)

    def play(self, program: str, line: str) -> None:
        """Let the machine answer ``program`` with a line of shell."""
        self._program(self.bin / program, line)

    def installer(self, script: str, program: str, text: str, *, fails_first: bool = False) -> None:
        """Serve an installer that puts ``program`` in the home folder, perhaps only the second time."""
        ready = self.folder / f"{script}-program"
        self._program(ready, text)
        once = f"[ -e {ready}.tried ] || {{ : >{ready}.tried; {BROKEN}; }}\n" if fails_first else ""
        target = self.home / program
        (self.folder / script).write_text(f"{once}mkdir -p {target.parent} && cp {ready} {target}\n")

    def fetched(self) -> list[str]:
        return (self.folder / "fetched").read_text().split()

    def run(self, files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        """Run the sent setup script, its machine-wide folders moved into this one."""
        del stdin
        for name, content in files.items():
            (self.folder / name).write_bytes(content)
        places = {
            "/usr/bin:/bin": self.bin,
            '"/tmp /var/tmp /dev/shm"': self.shared,
            "/home/agent": self.home,
            "/root": self.folder,
            "tmp/opencode.json": self.folder / "opencode.json",
        }
        script = self.folder / sandbox_room.ROOM_FILE
        moved = re.sub("|".join(places), lambda at: str(places[at[0]]), script.read_text())
        script.write_text(moved)
        done = subprocess.run(
            [str(self.bin / argv[0]), *argv[1:]],
            cwd=self.folder,
            env={"PATH": str(self.bin)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        self.exit_codes.append(done.returncode)
        for name in ("out.bundle", "report.json"):
            if (self.folder / name).exists():
                files[name] = (self.folder / name).read_bytes()
        return ExecResult(exit_code=done.returncode, timed_out=False, output_tail=done.stdout)
