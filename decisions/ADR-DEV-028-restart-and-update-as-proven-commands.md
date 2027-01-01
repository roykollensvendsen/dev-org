# ADR-DEV-028: Restart and update dev-org's engine as proven commands

How it is enforced: `src/dev_org/service/loop/loop_control/tests/test_cli_restart_update.py` and
`tests/test_documented_commands.py`.

## Status

Proposed. Implemented for `dev-org update` and `dev-org restart` (t-GH-531).

## Context

Restarting OpenCode to pick up a changed `opencode.jsonc` or a new OpenCode
version must be safe for every session dev-org itself runs: an ACP engine
session mid-delivery dies on a hard stop and leaves the aborted-worktree mess
that t-GH-524 was written to prevent. For a long time the operator picked the
moment by hand, inspecting live processes manually. The three-phase form —
`dev-org stop`, `dev-org update`, `dev-org start` — turns the dangerous
procedure into inspectable, testable commands, and `dev-org restart` is a
convenience alias that runs the phases in order.

The specification already names `update` and `restart` as administration
targets (CLI-R47) and requires the administration commands to take `--dry-run`
(command-line.md table). The tension: CLI-R47's literal text says `dev-org
update` "upgrades the engine program", but the runnable/documented-command
rule (CLI-R31, enforced by `test_documented_commands.py`) plus the
administration table's `--dry-run` requirement make a plain `update` that
immediately upgrades dangerous: a careless run (or a documented example that CI
executes when opencode is present) would genuinely upgrade the engine.

## Options considered

- **`update` upgrades by default, exactly as CLI-R47 reads.** Most literal, but
  a documented run that CI executes would shell out to a real `opencode
  upgrade` — a non-deterministic, heavy, mode-changing step inside a test
  suite and a footgun for the operator.
- **`update` reports by default and upgrades only with `--apply`.** Plain
  `dev-org update` names the installed version and what it would upgrade to and
  exits 0 without touching the engine; `--apply` (and `restart --update`)
  actually run the upgrade. Safe, deterministic, CI-runnable, and one half of
  the dry-run the administration table mandates.
- **New verbs, leaving `start`/`stop` untouched.** Avoided redefining the
  documented loop-state `start`/`stop`, at the cost of deviating from the
  mandate's command names.

## Decision

`dev-org update` and `dev-org restart` are added as administration commands.
`dev-org update` refuses while any dev-org engine session is live (``stop
first: N session(s) running``) and otherwise reports the current OpenCode
version and the target; only `--apply` runs `opencode upgrade <target>` and
then verifies the new version with `opencode --version`. A failed upgrade
exits non-zero and changes nothing else. `dev-org restart` composes `stop` +
`start` (the ``stop`` we already ship, CLI-R26, which returns at once and
never cuts a delivery), and waits — bounded — in between for every live engine
session and delivery to drain, reporting `not yet — <delivery> is running`
and journaling each wait reason; with `--update` it runs an upgrading `update`
in the stopped window between the drain and `start`. The wait lives on
`restart` (not on the standalone `stop`), because CLI-R26 already promises
`stop` returns at once and lets a running attempt finish on its own (DEL-R19),
and that contract is what the night watch, the voice surface, the board states
and the documentation all build on. A restart that waits out its bound (default
2 h, `--timeout` to change it) exits non-zero and touches nothing. None of the
commands constructs a kill or pkill command line, and none touches the
operator's own interactive session.

This interprets CLI-R47's "upgrades the engine program" as "upgrades the
engine program when asked to apply it", keeping plain `update` a safe, visible
report — the same safety the administration table's `--dry-run` gives every
other command. If the owner prefers the literal reading, the `--apply` gate is
a one-line change to `update_engine`.

## Consequences

- The operator can restart and upgrade audibly and safely; the procedure no
  longer needs a person watching live processes.
- `update` without `--apply` never touches the engine, so it is safe to run
  and to document; `restart --update` is the one explicit upgrading path.
- The command that actually upgrades is opt-in, which guards against an
  upgrading side-effect inside a test or a careless shell.
- `stop` keeps its shipped CLI-R26 meaning (return at once, never cut a
  delivery); the bounded wait-and-drain lives on `restart`, so no existing
  consumer (the night watch, the voice surface, the board) sees `stop` start
  to block. This slightly rewords the t-GH-531 mandate's ``stop``-waits
  description; if the owner wants the standalone `stop` to wait instead, the
  drain call moves from `restart` into `stop_loop` (see the decision above).
- Spec CLI-R47's wording ("upgrades the engine program only while the loop is
  stopped") will read as "updates the engine program only while stopped and
  when --apply is asked"; the command-line page should note the `--apply` gate.

## Related

- `spec/surfaces/command-line.md` — CLI-R47, CLI-R31, the administration table.
- `decisions/ADR-DEV-011-module-placement-follows-responsibility.md`,
  `decisions/ADR-DEV-012-core-depends-on-contracts-not-concretes.md` — the
  commands are thin adapters over `dev_org.service`, the composition root.
- t-GH-524 — the aborted-worktree self-heal the drain must not defeat.
