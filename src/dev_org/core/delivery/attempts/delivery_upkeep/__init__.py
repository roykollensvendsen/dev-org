"""The delivery's housekeeping, kept apart from the runner (issue #5306).

The loop's door needs the sweeps of old worktrees, test runs and scratch
folders, the list of page generators, and where the shared checkout lives.
These parts import nothing from :mod:`dev_org.core.delivery.steps.delivery`, so reaching
them does not reach everything the runner reaches. The runner imports them.
"""
