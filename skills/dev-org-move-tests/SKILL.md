---
name: dev-org-move-tests
description: Move a module's tests, specification part and design notes into its own folder, and change how a pull request chooses its tests, without breaking CI or the test choice. Use when working on epic #5765 or #1026, moving files out of the shared tests/ folder or the shared specification, or changing src/dev_org/core/delivery/checks/module_tests.py or import_reach.py.
last_reviewed: 2026-12-30 (lessons from issues #5758, #5759, #5766, #5773 and #6012, Roy 29.12)
---

# Move a module's tests and documents into its folder

ADR-DEV-036 gives each module a folder with its code, its tests, its part of
the specification, its design notes and its agent file. The work is epic
#5765. The point is speed: a pull request should run only the tests its
change can reach, and a worker given one module should touch only that
folder. These are the lessons from the first day of the work.

## Measure first

- Check how often the test choice really narrows before and after a change.
  On 29.12, 114 of the last 115 commits on main still ran the whole suite.
  The module rule gave up whenever a file lay outside a declared module, or
  a module named no tests.
- Choosing by real imports would have picked a median of 22 % of the test
  files. Count test files reached per commit over the last hundred commits
  on main, and put the numbers in the pull request.
- The push to main always runs the whole suite. A test the choice misses is
  caught there, after the merge, so a narrow choice is safe to try.

## The rules of the test choice

- `src/dev_org/core/delivery/checks/module_tests.py` is loaded by CI before the project is
  installed, with the machine's own Python. It may import the standard
  library alone. A test checks its import statements with `ast`. Naming the
  package inside a function, as a first try before loading a file by path,
  is allowed.
- The architecture check finds a module only when its full dotted name is
  written out as a string. Do not build the name from parts to hide it.
- A test file that imports nothing from `dev_org` always runs, since nothing
  shows what it needs. So a fake test file in a test must import its module,
  or it is chosen for every change.
- A change to `pyproject.toml`, `uv.lock`, a `conftest.py`, or any file that
  is not Python runs the whole suite.
- The narrow CI job lints and tests the list it is given, but types only the
  paths under `src/`, as the whole check does. Test files are never held to
  strict typing (issue #5810).
- A choice of more than half the test files runs the parallel groups
  instead: one job with nearly every test is three times slower than the
  groups, and timed tests fail in it (issue #5819).
- Before that rule gives up, a pull request takes one hop of imports instead
  (issue #6002): the changed tests, the tests that import a changed file
  themselves, the tests in the module's own `tests/` folder (or the nearest
  one around a file in no declared module), the guards, the tests that import
  nothing, and every test whose name holds `contract`. Only a one-hop choice
  still above half the suite, or a broad file (`pyproject.toml`, `uv.lock`,
  any `conftest.py`, the root one included), runs the groups.

## Moving files

- Find the owners first: `dev-org tests owners --json` for test files and
  `dev-org docs owners --json` for specification headings and design notes.
  A file shared by two modules stays where it is until one owner is clear.
- Move with `git mv`, one layer of modules per pull request. A move is
  mechanical: a command or script does it, and a model fixes only what stays
  red. One model delivery per module costs a whole CI run each time.
- A module's tests are the files in its `tests/` folder. Pytest collects that
  folder and the test choice counts it, so list it nowhere.
- When tests move, rename their paths in `.test_durations`, or the time guard
  turns red. Recount the `parents[...]` of any path built from `__file__`.
- `mypy src` follows an import from a moved test into the shared `tests/`
  folder. Move a helper it needs along with it.
- `mypy src` also types the moved test itself, which the shared folder never
  did. Narrow an optional value (`assert x is not None`) before using it, and
  run `mypy` on the new folder before pushing; issue #6012 lost a CI run here.
- The fixtures of `tests/conftest.py` do not reach a module's own `tests/`
  folder, including the one that gives each test its own state and config
  folders. A moved test that writes state would then touch the live loop's
  files. Add an autouse fixture setting `DEVORG_STATE_DIR` and
  `DEVORG_CONFIG_DIR` to `tmp_path`, as
  `src/dev_org/adapters/gateway/board_read/tests/conftest.py` does, unless the folder
  already has one (`service/delivery/steer/tests`, `entries/tui/tests`). Three copies exist on 30.12;
  a shared pytest plugin would be the better home before more are added.
- Leave a one-line link where a specification heading stood, so old links
  still resolve.

## Shared files that collide

- Two pull requests that both add a section to the end of
  `docs/design/module-map.md` conflict. Keep both sections when you resolve
  it.
- A new command must be added to a class in `src/dev_org/foundation/policy/owner_only.py`.
  A command that only reads goes under LOOK. The merge pass holds any change
  to that file for review, so say in the pull request that the command only
  reads.

## Guards a move must pass locally

- `tests/test_every_git_call_has_a_time_limit.py`: every git or gh call has a
  time limit.
- `tests/test_<module>_module_tests.py`: the module's list of tests is
  complete.
- `tests/test_documented_commands.py`: every verb of a new command appears in
  a worked example in the documentation.

## Lessons from the whole move (30.12)

- Move in one go with a script, never per module by a model: 748 files moved,
  and four cheaper-model agents fixed the 120 failures on disjoint file lists.
- Owner: a `module.toml` listing, then the single owner, then a plurality of at
  least 60 % of the imports. Ties and repository-wide guards stay in `tests/`.
- Shared guards live in the root `conftest.py`; `pythonpath = [".", "tests"]`
  keeps shared helpers importable. A child pytest with `-p conftest` needs the
  repository root on its `PYTHONPATH`.
- A path rewrite also changes fake paths in test data: restore those.
- Guards that list a module's files or scan `src/` must skip `tests` folders.
- Open pull requests still import `tests.test_x`: keep a temporary import
  bridge (#6042), and hold other merges while the move's CI runs (#6047).
- Compare the collected test count with main before opening the pull request.
