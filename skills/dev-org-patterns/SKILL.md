---
name: dev-org-patterns
description: Match a problem seen in dev-org's code to the design pattern that fixes it, and a smell the quality measures show to the skill that removes it. An index over the Gang of Four patterns, Fowler's code smells, Seemann's composition root and Cockburn's ports and adapters, each tied to a real place in this codebase. Use before introducing a pattern, a port, a factory or a new wiring module, when a review says "this should be a strategy" or similar, or when `dev-org quality` flags a smell and the fix is unclear.
last_reviewed: 2026-12-31 (issue #3322)
---

# Problems here, the patterns that fix them, and the smells that show them

Start from the problem, never from the pattern. A pattern is a name for a
shape that solved a problem before; applied by template it adds a layer and
a file and solves nothing. Read what hurts first (a change that reaches too
far, a module that names every concrete class, a function nobody can test
alone), then look up the pattern below. A new abstraction needs at least two
real users (specification 3.3): a port with one adapter and no test double is
the smell called speculative generality, not a design. Where code belongs is
the [architecture skill](../dev-org-architecture/SKILL.md); this page only
says which shape fits.

Sources, named not quoted: the Gang of Four catalogue (Gamma, Helm, Johnson
and Vlissides, 1994), Fowler's *Refactoring* for the smells, Seemann's
*Dependency Injection* for the composition root and the service locator
anti-pattern, and Cockburn's ports and adapters.

## 1. Problem here, pattern, local example, where not

| Problem here | Pattern | Local example | Where not |
|---|---|---|---|
| A module builds or imports the concrete parts it runs, so it reaches half the system | Composition root and dependency injection: the caller that already reaches everything builds the parts and hands them in | `AttemptParts` in `src/dev_org/service/loop/loop_control/start.py`, built in `src/dev_org/service/board/look_wiring.py` (PR #6172); `GroomParts` in `src/dev_org/entries/commands/work/work_groom.py`, built by the command line (PR #6314) | Never in a new wiring module that everything imports; that module eats the gain (section 0 of the [decouple skill](../dev-org-decouple/SKILL.md)) |
| The core must call GitHub, an engine or a host without knowing how | Ports and adapters: the core defines a `Protocol`, `gateway/` and `agents/` implement it (ADR-DEV-012, ADR-DEV-043) | `AgentAdapter` in `src/dev_org/model/contracts/adapter_contracts/engine.py`; `Gateway` and `MergeAdapter` in `src/dev_org/model/contracts/adapter_contracts/gateway.py` | A port with one adapter and no double in the tests |
| The same job is done several ways and the way is picked per case | Strategy: interchangeable objects behind one contract | The engines behind `AgentAdapter` (OpenCode, Claude Code, Codex, scripted); `src/dev_org/service/delivery/engine_choice.py` picks one per issue | Two branches that never grow; an `if` is clearer |
| An outside tool or service has its own shape | Adapter: wrap it so it meets the contract the core asked for | `src/dev_org/adapters/agents/codex_adapter.py` drives the unmodified `codex` CLI behind `AgentAdapter` | Our own code; change it to fit instead of wrapping it |
| The caller learns only at run time which kind to build | Factory: a table from a name to a builder | `src/dev_org/adapters/agents/registry.py`: `EngineSpec`, `register`, `lookup`, the `_build_*` functions | When the kind is known when the code is written; call the class |
| Many named actions share one entry point | Command: each action is a callable in a table, run by name | `_HANDLER` in `src/dev_org/cli.py`, name to handler | A single action; a table of one is noise |
| Many places must hear what the loop did, and the loop must not know them | Observer, here an event sink: the loop calls a callable with each event | `loop_event_sink` in `src/dev_org/service/loop/loop_events.py`, writing through `src/dev_org/service/journal/sinks/` | When there is one listener that never changes; call it |
| Several classes share the steps of one algorithm and differ in a few | Template Method: a base runs the steps and leaves hooks | The board loop mixins in `src/dev_org/core/board/loop/board_loop/` (`selection.py`, `accounting.py`) leave `_emit` and others to `BoardLoop` in `loop.py` | Almost everywhere: hooks spread one class over many files; prefer handing in a function. Use sparingly |

Python makes some catalogue entries trivial: Iterator is a generator,
Singleton is a module, Decorator is often a plain function or `@` decorator,
and a one-method Strategy or Command can be a function. Do not write classes
for them.

## 2. Smell, how dev-org measures it, the skill that fixes it

| Smell | How dev-org measures it | Fix |
|---|---|---|
| Service locator, or handing in a whole module, `Any` or a lookup by name | Cut E on 31.12 removed the import line but left every concrete name; the checks refuse it (#6316) | Hand in the narrow parts from a composition root: section 0 of [dev-org-decouple](../dev-org-decouple/SKILL.md) |
| A facade or door that only moves imports | The doors of 24.12-25.12: net fan-out rose; `dev-org quality --edges` shows no fall | Section 3 of [dev-org-decouple](../dev-org-decouple/SKILL.md) |
| Shotgun surgery: one change edits many modules | `change_coupling` in `dev-org quality --json`; the command line and completion changed together 68 times | Give the shared knowledge one owner that both read; [dev-org-responsibility-split](../dev-org-responsibility-split/SKILL.md) |
| Divergent change, a god module with many jobs | `fan_out` and `reach` in `dev-org quality --json`, extra jobs in the Quality view, a file over 800 lines | [dev-org-responsibility-split](../dev-org-responsibility-split/SKILL.md) |
| Long method, complex method | `cc_max` over 10, `functions_over_80` | [dev-org-reduce-complexity](../dev-org-reduce-complexity/SKILL.md) |
| Long parameter list, flag argument | `most_args` | [dev-org-shorten-arguments](../dev-org-shorten-arguments/SKILL.md) |
| Feature envy: code that mostly uses another module's names | The names crossing an import in `dev-org quality --edges` | Move the code to the owner of those names: section 2 of [dev-org-decouple](../dev-org-decouple/SKILL.md) |
| Wide contract: users take a whole protocol and use a little | Many modules take one large `Protocol` | [dev-org-narrow-contract](../dev-org-narrow-contract/SKILL.md) |
| Speculative generality: a `Protocol` with one implementation | Not measured; count implementers and test doubles by grep | Inline it until a second user exists (specification 3.3); question 4 of the [architecture skill](../dev-org-architecture/SKILL.md) |
| A lower layer imports a higher one | Upward imports in the layer check of `tests/test_architecture.py` | [dev-org-fix-upward-import](../dev-org-fix-upward-import/SKILL.md) |
| Cyclic dependency | The cycle check in `tests/test_architecture.py` | [dev-org-break-import-cycle](../dev-org-break-import-cycle/SKILL.md) |

## 3. Module roles

Each module declares one role from this fixed list. The names are a
vocabulary for a later coverage map, where a module with no role shows white.
A module that needs two roles has two jobs; split it.

| Role | What it may import | Local example | Smell: the module breaks its role |
|---|---|---|---|
| command | One CLI verb; contracts and domain logic, never an adapter | `src/dev_org/entries/commands/work/work_groom.py` | It imports `gateway.*` or `agents.*`, or takes a module object (service locator) |
| composition root | Everything; it puts the program together, and nothing imports it | `src/dev_org/cli.py`, `src/dev_org/service/board/look_wiring.py` | Another module imports it, or it holds rules instead of wiring |
| port | A `Protocol` the core owns; value types only | `src/dev_org/model/contracts/adapter_contracts/engine.py` | One implementation and no test double (speculative generality), or users take it whole and use a little (wide contract) |
| adapter | Implements a port; its outside tool and the port | `src/dev_org/adapters/gateway/github/`, `src/dev_org/adapters/agents/codex_adapter.py` | The core imports it by name, or it decides policy the core owns |
| domain logic | Core rules; value types and ports, no I/O | `src/dev_org/core/generation/build/budget.py` | It opens files, runs processes or calls the network |
| value types | Dataclasses, enums, constants; almost nothing | `src/dev_org/model/names/labels.py` | It grows behaviour or imports a service (divergent change) |
| catalogue | A flat list of like units that never import each other | `src/dev_org/entries/commands/` | Units import each other, or one unit grows into a god module |

## 4. Before you apply a pattern

- Name the problem in one sentence and the measure that shows it (a row of
  section 2), with its number before the change.
- Name the two real users of any new contract, factory or sink. One user
  means no abstraction yet.
- Write the plan as the imports it removes and those it adds, and predict it
  with `dev-org quality --try-cut A:B --add C:D ...` as in
  [dev-org-decouple](../dev-org-decouple/SKILL.md). Start only if the total falls.
- After the change, read the same measure again and put both numbers in the
  pull request.
