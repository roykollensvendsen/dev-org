---
name: dev-org-architecture
description: Evaluate architecture decisions in dev-org before and during a change: which layer owns the decision, whether the core depends only on contracts, whether a new abstraction has real consumers, and when a decision becomes an ADR. Use when a change crosses a module/layer boundary, introduces an adapter, port, or service, moves code between modules, or asks whether a design is well-placed.
last_reviewed: 2026-12-22 (improving over time, issue #3008)
---

# Architecture decisions in dev-org

The [system specification](../../dev-org-specification.md) (section 3) and the
decision records (ADRs) in [`decisions/`](../../decisions/README.md) are
authoritative; [`tests/test_architecture.py`](../../tests/test_architecture.py)
guards them. This skill is the procedure for work that touches a boundary.

## The layer map

Six levels, each a role, from the lowest (0) to the highest (5). An import may
point sideways or down. `src/dev_org/core/quality/profile.py` places each module.

- 0 `state`: domain models, events, the store; and `support`, small helpers.
- 1 `policy`: the policy engine; and `core-common`, rules the adapters share.
- 2 `agents`, `gateway`, `machines`: the adapters and their *protocols*.
- 3 `core`: lifecycle, planning, the delivery runner.
- 4 `service`: composition, which chooses the adapters and hands them on.
- 5 `commands`, `tui`, `voice`, `api`: what a person or a program calls.

## The three rules (enforced mechanically)

1. **Placement follows responsibility** (ADR-DEV-011): a concrete adapter
   belongs in `gateway/` or `agents/`, never in `core/`. `core/` holds
   lifecycle and policy services and may define adapter *protocols*.
2. **The core depends on contracts, never on concrete adapters**
   (ADR-DEV-012): `core/` may import `agents.protocol` or `gateway.protocol`,
   never `agents.acp`, `gateway.github`, etc. Choosing which engine
   or adapter to run is a caller's job (the CLI, a config, a factory). The
   module graph has no import cycles.
3. **A new abstraction needs documented need and real consumers**
   (specification 3.3): no port, service, or adapter for one hypothetical
   user. Before creating one, name at least two real or simulated users.

Cutting a contract that many modules take whole but use little of is the
[narrow contract skill](../dev-org-narrow-contract/SKILL.md).

`tests/test_architecture.py` fails CI on any violation. If you are about to
add a rule to this file, add the test for it in the same change.

## When to stop and evaluate

Ask these questions before a change that crosses a boundary, and stop if
any answer is unclear:

1. **Which layer owns this decision?** The layer that has the context for
   it. A crash-recovery decision belongs in the core's delivery flow; a
   "does this engine commit itself" decision belongs in the engine adapter.
   Coordination lands where the context is, not next to the code it touched.
2. **Does the core know *how* or only *what*?** If the core reads an
   adapter's internals (a capability via `getattr`, a concrete import, a
   git-poll it could not see), the how has leaked upward. The core should
   only know the contract.
3. **Is this an engine- or adapter-specific workaround?** If a change makes
   the core do something because *one* engine behaves a certain way, that
   behaviour belongs in that engine's adapter — not in a core branch. An
   adapter that cannot deliver raises its contract error; the core wraps it,
   never guesses around it.
4. **Is this a premature port?** A new Protocol, service, or adapter with
   one user is a guess with a name. Either find the second user or wait.
5. **Which of the five run rules does it meet, and on which foundation?**
   Answer each for a new part (specification, section 9.6):
   - RUN-R1, mistake-proofing: does a form check mend what a script can mend
     before it refuses finished work?
   - RUN-R2, crash-only and leases: does every exit, a crash or a refusal too,
     keep the work and give back the claim?
   - RUN-R3, hermetic builds: do its checks run locally, isolated as in CI?
   - RUN-R4, flow and queues: does only the one scheduler start or finish it?
   - RUN-R5, contract tests: is each contract a versioned schema, tested on
     both sides?
   - Which delivery metric would show it helped (section 8.3)?

## When a decision becomes an ADR

A decision that costs more to reverse than to take is an ADR **before** the
code that rests on it, in the form [`decisions/README.md`](../../decisions/README.md)
gives, with its row in the index. The ADR is what a reviewer reads; the guards
in `tests/test_architecture.py` enforce the rule it records.

## Improving the architecture over time

Measure the architecture; never draw a new one. The six levels are roles and
stay: **never add a top level.** Propose a sub-level inside a big level only
with a measurement behind it. With no finding, change nothing. Take one finding
through four steps:

1. **Measure** with `uv run dev-org quality --json`, and quote the numbers.
   - *The pain measure*: `system.painful` names the modules many others lean on
     that also change often. Start there; leave pain nobody touches alone.
   - *Sub-levels*: the order, bottom up, that imports inside one level already
     give. Issue #3006 adds the printout; until then, count the imports.
   - *Upward imports*: `upward` lists those between levels.
2. **Decide** in a decision record: the numbers, the options, the choice.
3. **Move in small steps**: one module or import per pull request, behaviour
   unchanged. Measure again; the number in the decision must have improved.
4. **Guard** with a test that refuses new breaches. *Its list of exceptions*
   holds today's breaches, each with a reason or issue. It only shrinks.

What the measurement can reveal:

- **A cluster of modules that mostly use each other** becomes one module.
- **A module doing two jobs** (`jobs.extra_jobs`, or two groups of users) is
  [split by responsibility](../dev-org-responsibility-split/SKILL.md).
- **A module in the wrong level** (most imports point up) moves. Mend a
  [single upward import](../dev-org-fix-upward-import/SKILL.md) in place.

## Moving a function or class: try `dev-org move` first

When a step moves a function, class or module-level variable to another
module, run the move tool before editing by hand:

```
uv run dev-org move src/dev_org/old_place.py helper src/dev_org/new_place.py
```

It moves the definition and rewrites every import of it, then prints the
files it changed. Python moves through rope, a refactoring library in the
optional `move` extra (`uv sync --extra move`). When it says `missing` (the
name is not defined at the top of SOURCE) or `no_mover` (the language has
none yet, such as Rust, or rope is not installed), nothing changed: move the
code by hand as before. After a move, run `ruff format` and `ruff check` on
the changed files, because rope's import style differs from this repository's.
Edit by hand only what the tool cannot do, such as a docstring that names the
old place.

## The commonest failure and its fix

The commonest failure is a workaround landing in the wrong layer because it was
next to the code being touched, such as an engine's commit behaviour read with
`getattr` in the delivery runner. Move the responsibility to the layer that owns
it, and add a guard in the same change so it cannot recur.

In another project dev-org delivers in, these rules do not travel; follow
[dev-org-host-architecture](../dev-org-host-architecture/SKILL.md) instead.
