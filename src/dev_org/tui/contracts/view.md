# Contract `view`, version 1

Provided by `dev_org.tui` (MOD-R9). Form: a command.

The terminal view as the rest of dev-org starts it. `dev_org.tui.command.top`
is the `dev-org top` command: on a terminal it runs the screens, off one it
prints the `status` and `places` view documents once. `python -m
dev_org.tui.shots <folder>` writes one picture per screen, for a pull request,
and one per sub-view of a project's tab. Beside them it writes `views.json`,
which maps a sub-view's picture to the `files` that draw it alone and to the
approved `demo` it was built to, when it has one. `--demo <folder>` writes the
demo's picture of each sub-view it has, under the same names.

A consumer names it as `dev_org.tui:view@1`. A change that breaks a consumer
raises the major version and is a manager's issue (MOD-R3).
