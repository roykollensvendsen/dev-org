# Contract `view`, version 1

Provided by `dev_org.tui` (MOD-R9). Form: a command.

The terminal view as the rest of dev-org starts it. `dev_org.tui.command.top`
is the `dev-org top` command: on a terminal it runs the screens, off one it
prints the `status` and `places` view documents once. `python -m
dev_org.tui.shots <folder>` writes one picture per screen, for a pull request:
each section, each project tab, each Quality view as `quality-<view>`, and
each view of the approved demo as `demo-quality-<view>`, to stand beside it.

A consumer names it as `dev_org.tui:view@1`. A change that breaks a consumer
raises the major version and is a manager's issue (MOD-R3).
