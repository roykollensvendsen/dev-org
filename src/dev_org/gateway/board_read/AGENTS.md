# board-read

This module owns the loop's reads of the board: the open issues the loop picks
from, the open pull requests that hold an issue, the states of dependencies
off the open board, the local file board, and the loop labels a start makes.

- It moved out of the service unchanged (slice S6 of the module map, issue #1779).
  The service imports the names back, so `service._fetch_open_issues` still works.
- The caller hands in how a `gh` command runs (`run=`); the service passes one
  signed in as the app. This module never imports the service, settings,
  attempts, commands or `gh_auth`.
- Its tests are `tests/test_board_read.py`, with `tests/test_board_loop.py` and
  `tests/test_unreadable_dependency.py` through the service names.
