"""The night watch trims its log in place so live writers keep writing (t-GH-791).

The watch's delivery loop is started with its stdout/stderr redirected onto the
same night-watch.log, so that log is open *and held* by the loop the whole
night. The old trim wrote the tail to a temp file and renamed it over the log
(``tail`` then ``mv``), which swapped the inode out from under the loop: the
loop's fd kept pointing at the now-unnamed deleted inode, and from the first
trim on everything the loop printed itself -- why a delivery ended, with
result 1 -- vanished (night of 13 December: fd/1 and fd/2 of the loop pointed
at ``night-watch.log (deleted)``).

The fix (``trim_log``) trims in place: it stages the kept tail in a temp file
and writes it back through the *same* inode, so a process already writing to
the log goes on writing to the file the operator reads. These tests prove the
acceptance criteria: the trim keeps the same file (same inode), and a writer
that holds the log open across a trim still has its post-trim line appear in
the log.

The functions are sourced from scripts/night-watch.sh (which has no source-call
guard), as the other watch tests do, and driven against a throwaway log so
nothing on the machine is touched.
"""

from __future__ import annotations

import pathlib
import subprocess

ROOT = pathlib.Path(__file__).parent.parent

#: The watch script up to (but not including) the health/dispatch body: just the
#: variable defaults and function definitions, so a test can source it and drive
#: ``trim_log`` in isolation.
WATCH_FUNCS = (
    (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
)


def _run_trim_harness(tmp_path: pathlib.Path, cap: int, seed_lines: int) -> str:
    """Run a harness that seeds a log, holds it open, trims, then writes again.

    The harness sources the watch functions and points ``LOG`` at a throwaway
    file in the test's tmp dir. It seeds the file with more than ``cap`` lines,
    pins the inode, opens a second fd on the log in append mode exactly as the
    delivery loop holds fd 1/2 for the whole night, calls ``trim_log``, writes a
    marker line through that still-open fd, and reports the inode before/after
    and whether the writer's post-trim line is visible in the log.
    """
    log = tmp_path / "night-watch.log"
    harness = tmp_path / "trim-harness.sh"
    harness.write_text(
        f"set -u\n{WATCH_FUNCS}\n"
        f'LOG="{log}"\n'
        f"LOG_CAP_LINES={cap}\n"
        f'seq 1 {seed_lines} >"$LOG"\n'
        'inode_before="$(stat -c %i "$LOG")"\n'
        # Hold the log open for append, like the loop's fd 1/2, so a rename
        # would leave this fd on a deleted inode.
        'exec 3>>"$LOG"\n'
        "trim_log\n"
        'printf "AFTER-TRIM\\n" >&3\n'
        "exec 3>&-\n"
        'inode_after="$(stat -c %i "$LOG")"\n'
        'printf "inode:%s:%s\\n" "$inode_before" "$inode_after"\n'
        'printf "equals:%s\\n" "$( [ "$inode_before" = "$inode_after" ] && echo yes || echo no )"\n'
        'if grep -Fxq "AFTER-TRIM" "$LOG"; then echo "writer-seen:yes"; else echo "writer-seen:no"; fi\n'
        'printf \'lines:%s\\n\' "$(wc -l <"$LOG")"\n',
        encoding="utf-8",
    )
    done = subprocess.run(
        ["bash", str(harness)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, f"harness failed:\n{done.stdout}\n{done.stderr}"
    return done.stdout


def test_trim_keeps_the_same_file(tmp_path: pathlib.Path) -> None:
    """AC1: trimming keeps the same file, so a live writer keeps the named file.

    The inode is unchanged across the trim: the watch rewrites the tail through
    the same file rather than renaming a new one over it, so a process already
    writing to the log cannot be left pointing at a deleted inode.
    """
    out = _run_trim_harness(tmp_path, cap=5, seed_lines=20)

    assert "equals:yes" in out  # the same inode survived the trim
    # The bound still holds after the trim: only the kept tail (5) remains,
    # before the harness's own post-trim marker line (+1 = 6).
    assert "lines:6" in out


def test_a_writer_across_the_trim_still_lands_in_the_log(tmp_path: pathlib.Path) -> None:
    """AC2: a writer that holds the log open across a trim is still read.

    The loop holds fd 1/2 on the log for the whole night; after the trim it goes
    on writing to the file the operator reads, so the post-trim line the writer
    emits shows up in the named log.
    """
    out = _run_trim_harness(tmp_path, cap=8, seed_lines=11)

    assert "writer-seen:yes" in out
    text = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    # The kept tail (last cap lines: 4..11) is present, then the writer's line.
    assert text.startswith("4\n")
    assert text.rstrip().endswith("AFTER-TRIM")
    assert "AFTER-TRIM" in text
