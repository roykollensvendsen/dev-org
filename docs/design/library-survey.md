# Which hand-written parts could a library replace?

dev-org has general-purpose code of its own: file locks, text wrapping, a
reader for Rust files, and more. This note asks which of it a well-kept
library, Python's standard library or a package already installed could do
instead. It is a survey and changes no product code.

Read on main at commit `c242b788`, on 25 December 2026. Graph code is left
out, because [the plan for a graph library](graph-library.md) covers it.

## The short answer

Little of this code should go to a new package. The best gains come from the
standard library and from keeping one copy where dev-org has several. No new
dependency is recommended now. One, `tree-sitter`, is worth a second look if
Rust projects become common.

## Ranked by gain against cost

"Lines" are product lines added and removed in a trial, tests not counted.
A figure marked *est.* is an estimate; every other figure was measured.

| # | Hand-written part | Could be replaced by | Lines | New package | Advice |
|---|---|---|---|---|---|
| 1 | Three ways to blank out comments and strings in Rust files | the best of the three, already ours | +6 -36 | none | Do it; it also mends a fault |
| 2 | File locks and whole-file writes, repeated in 13 files | one small file of our own over the standard library | +83 -145 | none | Do it |
| 3 | A new GitHub sign-in for every call | the token reuse in `gh_auth.py` | about +10, *est.* | none | Do it |
| 4 | Path patterns such as `spec/**` | `glob.translate` in the standard library | +3 -34 | none | Do it, with more tests first |
| 5 | Encoding a signature by hand | `cryptography`, already used in that file | +2 -7 | none | Do it when the file is next changed |
| 6 | The same duration text, written three times | one of the three | about -20, *est.* | none | Do it when a file is next changed |
| 7 | The Rust reader | `tree-sitter` and `tree-sitter-rust` | +127 -358 | two | Wait |
| 8 | Finding running processes | `psutil` | +17 -52 | one | Keep our own |
| 9 | The width of text on a screen | `rich`, already installed | +7 -20 | none | Keep our own for now |

## What the trials showed

Seven swaps, numbers 1, 2, 4, 5, 7, 8 and 9, were made in a throwaway copy.
None of them is committed.

### 1. One way to blank out Rust text

The quality measure reads Rust files as text. Before it counts anything it
blanks out comments and strings. `functions.py`, `imports.py` and
`__init__.py` in `agents/quality_rust/` each do that in their own way.

All of them were run on 788 files from six public Rust packages, 266,716
lines in all. The reader in `imports.py` gave up on 54 files that are valid
Rust. In 50 of them the cause was a string that goes on after a backslash at
the end of a line. The coupling of such a file is then shown as not measured.

With the `mask` function from `functions.py` in all three places, no file was
given up. Every other file kept the same imports. The 80 Rust tests passed
and 2 were skipped, as they need tools this machine lacks. Reading imports
took 0.67 seconds for all files, against 0.49 before.

### 2. One file for locks and safe writes

Two habits are repeated. One takes a lock, so two processes never do the same
work at once. The other writes a new file beside the old one and swaps it in,
so a reader never sees half a file. The copies differ in small ways: some
use a fixed name for the new file, so two writers could meet in it.

The trial put both in a new `state/files.py` of 44 lines and used it in 13
files. The type check passed. Of 991 related tests, 984 passed and five
failed. The other two were skipped or expected to fail. The five have plain reasons:

- three want the new import declared in `module.toml` or in a test's list;
- one wants the layer diagram drawn again;
- one calls the old lock function with an argument the trial renamed.

The propagation cost (the mean share of all modules that one module depends
on) stayed at 9.78 percent. Each swap-in now also waits for the disk, as the
trace file already did. That is safer and a little slower; it was not timed.

The `filelock` package was considered instead. It would replace only the
lock, about 15 lines of the new file, and took 64 ms to load. The log's own
lock in `core/log/store.py` stays as it is, since it locks the log file itself.

**Overlap:** `core/quality/measure.py` is being changed by issue #4205 and
issue #4265. Leave that file out until both are done.

### 3. Reuse the GitHub sign-in

`GitHubClient` in `gateway/github/client.py` asks for a new token before every
call. Ten reads made 30 requests in a trial with a stand-in for GitHub. A
token lasts an hour, and `gh_auth.py` already reuses its own for 45 minutes.
Doing the same here would make about 12 requests of those 30 (*est.*). The
time saved on a real hub was not measured.

A GitHub library was considered. `PyGithub` brings `requests`, `urllib3` and
`pynacl`. `githubkit` needs `httpx` below version 1, beside the `httpx2` that
is already installed. The hand-written calls are about 100 lines, so neither
pays for itself. Keep the client and add the reuse.

### 4. Path patterns

`core/protected_paths.py` turns a pattern into a regular expression by hand.
When it was written, on 8 December, `fnmatch` was rejected because its `*`
crosses folders. That reason holds, but `glob.translate`, new in Python 3.13,
does not have that fault.

The two gave the same answer for seven patterns, among them every default
one, on all 2,435 files of the repository. All related tests passed. A
pattern of another shape could change meaning, and a project can set its own.
So test those shapes first, and let the owner see the change. One match took
3.2 microseconds against 1.1, which nobody will notice.

### 5. The signature

`providers/attestation/amd.py` packs two numbers into a standard form by hand.
The `cryptography` package has `encode_dss_signature` for that. The result
was the same for 20,000 random signatures, and the tests passed.

The search also found that `cryptography` is imported by product code but
named only among the development packages in `pyproject.toml`. It is installed
today because `mcp` asks for it. It should be named as a real dependency.

### 7. A real parser for Rust

`tree-sitter` parses many languages, and the trial made our Rust code 231
lines shorter. All 80 tests of behaviour passed, apart from one that lists
the files in the folder. On the 788 real files the answers were not the same:

| | Our reader | `tree-sitter` |
|---|---|---|
| Functions found, in the 785 files both could read | 11,448 | 10,890 |
| Files where the functions differ | | 400 |
| Imports found, in files both could read | 2,642 | 2,350 |
| Files it could not read | 0 for functions, 54 for imports | 3 |
| Time for functions | 2.8 s | 2.7 s |
| Time for imports | 0.8 s | 7.4 s, not tuned |

In the examples looked at, most differences come from macros, Rust's way of
writing code that writes code. The parser does not look inside them, and our
reader does. Some come from comments at the start or end of a function. So the grades
of a Rust project would move, and not always closer to the truth.

ADR-DEV-040 named `lizard` for every language but Python. Issue #3207 later
asked for a reader with no new dependency. On part of the same files `lizard`
found 4,914 functions and ours 4,920; 4,083 had the same name and complexity.
It gives no imports, so it would replace only part of the reader. The record
and the code no longer agree, and the record should say what was chosen.

Look again when a real Rust project is on the board, or when a second
language is wanted. The two packages take 3.5 MB and load in 17 ms.

### 8. Processes

`psutil` found the same processes as `core/processes.py`. Finding one
attempt's processes took 12.2 ms against 3.0 ms. Three tests build a made-up
process table and would have to be written again. Those tests guard the rule
that tmux is never ended. Thirty-five lines are not worth touching that.

A smaller step is free: five files each ask whether a process is alive. They
could share `pid_alive` in `core/attempt_claim.py`, moved to a lower layer.

### 9. Text width

`rich.cells` knows more signs than `text_fit.py`. A joined emoji counted as
six columns there and nine in ours, with the text after it. The tests passed.
But the two differ on 1,877 single characters, and the terminal decides which
is right. dev-org's own signs came out the same. Change it if a view is seen
to be cut in the wrong place.

## Keep our own

| Part | Library | Why ours stays |
|---|---|---|
| Shell completion | `argcomplete`, `shtab` | ADR-DEV-018 rejected `argcomplete`. One table feeds both help and completion, and nothing has changed since. |
| Retry of `git fetch` | `tenacity`, `stamina` | About 20 lines with two kinds of failure, each with its own limit and its own trace record. |
| Database steps | `alembic` | There is one step after the first tables, and the code is 112 lines. `alembic` brings SQLAlchemy. The specification names both, so the owner should settle which is right. |
| Python complexity | `radon`, `complexipy` | About 30 lines that count as `radon` does. `radon` had its last release in March 2023. |
| Checks of log records | `pydantic`, already installed | The refusals name the field in the words of the log page. Moving them would keep the rules and change only their form. |
| Reading issues | `markdown-it-py`, already installed | The form is BOARD-R4, a small grammar of our own, not Markdown in general. |
| Times such as `2h` or `yesterday` | `dateparser` | The forms are fixed by LOG-R20. A library would accept more than the page allows. |
| tmux | `libtmux` | Most of the code is about what must never be closed, not about calling tmux. |
| Hiding secrets in text | `detect-secrets` | It searches files for secrets and is not made to mask text. Its last release was in May 2024. |
| Commit and wording checks in `scripts/` | `textstat` | The scripts are small and carry the project's own rules. |

These were judged by reading, not by a trial.

One more part has no caller at all. `cli_shell.py` holds a waiting line with
a moving sign, about 150 lines, and only its tests use it. CLI-R43 says every
waiting phase shows it. Either connect it or correct the page.

## The libraries, as PyPI described them on 25 December 2026

Size is the download for Linux, or the general one. All of them can be
installed on Python 3.14.

| Library | Version | Last release | Licence | Size | Needs | Type hints declared |
|---|---|---|---|---|---|---|
| `tree-sitter` | 0.27.0 | 2026-11-23 | MIT | 685 KB | nothing | yes |
| `tree-sitter-rust` | 0.24.2 | 2026-03-27 | MIT | 160 KB | nothing | yes |
| `lizard` | 1.26.2 | 2026-12-18 | MIT | 279 KB | 2 packages | no |
| `psutil` | 7.2.2 | 2026-01-28 | BSD-3-Clause | 151 KB | nothing | no |
| `filelock` | 4.7.0 | 2026-12-18 | MIT | 245 KB | nothing | no |
| `tenacity` | 9.2.1 | 2026-10-07 | Apache-2.0 | 31 KB | nothing | no |
| `PyGithub` | 2.11.0 | 2026-12-04 | LGPL | 462 KB | 4 packages | no |
| `githubkit` | 0.18.1 | 2026-12-24 | MIT | 42 KB | 6 packages | no |
| `alembic` | 1.20.1 | 2026-10-22 | MIT | 264 KB | 3 packages | no |
| `rich` (installed) | 15.0.0 | 2026-04-12 | MIT | 303 KB | 2 packages | yes |
| `cryptography` (installed) | 51.0.1 | 2026-12-04 | Apache-2.0 or BSD | 4.7 MB | 1 package | no |

The last column is what the package declares in its PyPI labels. A "no" may
still have hints. The project itself is locked to `cryptography` 50.0.2.

## Order

1. Number 1 first: it is the smallest, and it mends a fault.
2. Number 3 next, with a measurement on a real hub before and after.
3. Number 2, one group of files at a time, without `measure.py`.
4. Number 4, once the owner has agreed on what each pattern shape means.

Each is an ordinary issue and pull request of its own. None is on the board
because of this note.

## What was not looked at

- Every file was listed by name and size and searched for common patterns,
  but only the parts named here were read closely.
- Shell scripts, the workflows and the tests were not surveyed.
- The voice and MCP parts, the agent adapters and the drawing of the terminal
  view were only searched.
- The whole test suite was not run on any trial, only the related tests.
- No time was measured on a real hub or against the real GitHub.
