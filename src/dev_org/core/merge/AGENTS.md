# core/merge

## What it is for

Getting a pull request onto main and keeping main green.

A domain folder of the core layer (ADR-DEV-047). Its `module.toml` lists the
sibling domains and lower layers its code may import; each folder inside it keeps
its own guide.

## Judging main by its check runs (issue #6955)

The text of PR #6960 says each run on main has its own concurrency group. That is
not what main has now: a later commit put all main runs back in one group, for the
reason given in `.github/workflows/checks.yml`. Trust the workflow file.

- A main run in progress always finishes, but GitHub still replaces a waiting one.
  So a cancelled run on main is normal when merges come fast, and some commits
  never get a verdict of their own. Do not write code that waits for a verdict on
  one exact commit; look for a finished run on that commit or a later one.
- `superseded_red.py` leaves out a red run only when its log named the failing
  tests. A red run with no named test (a setup failure, or a log that could not be
  read) stays until a green run follows it.
- A later red run counts as passing a test when it names failing tests and that
  test is not among them. Nothing checks that the test ran there, so a job that
  died before its tests can hide a real failure.
- `MainWatchStep._runs` names the tests of every red run since the last green one
  before it leaves any out. Calling `red_stretch` on the gateway's raw runs skips
  both steps and brings the old red runs back.
- `main.checks_stale` needs at least one finished run among the runs read. When
  all of them were cancelled, nothing is written and `dev-org status` shows no
  MAIN line, so a missing line does not prove that main was checked lately.
- The event name is written twice: `CHECKS_STALE` in `checks_age.py` and
  `STALE_EVENT` in `entries/commands/status/main_checks_line.py`. Change both.
