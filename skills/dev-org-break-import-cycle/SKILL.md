---
name: dev-org-break-import-cycle
description: Break an import cycle between modules, where module A imports B and B, directly or through others, imports A back. Find the cycle and the one import that closes it, then either move the shared part down into a module both can import, or invert that one import so the lower module is handed what it needs. Make the move without changing behaviour and show the cycle is gone. Use when the Quality view marks a module "in cycle", `tests/test_architecture.py` reports an import cycle, or a cleanup issue names this skill.
last_reviewed: 2026-12-18 (written for issue #1692, part of epic #1608)
---

# Breaking an import cycle

Two modules in a cycle are one module in disguise: a change to either can
ripple back into the other, and neither can be tested, moved or read alone.
The goal is a module graph where every import points one way (Robert C.
Martin, *Clean Architecture*, chapter 14, the acyclic dependencies
principle).

Where a module belongs across layers is the
[architecture skill](../dev-org-architecture/SKILL.md); an import that
points up a layer without a cycle is the
[upward import skill](../dev-org-fix-upward-import/SKILL.md).

## 1. Find the cycle and its closing import

1. Run `uv run dev-org quality --json`. The `system` record lists
   `module_cycles`, each a list of modules; a module record with
   `"in_cycle": true` sits in one. Write the cycle down in order:
   `A -> B -> C -> A`.
2. For each arrow, list the names one module takes from the next:
   `grep -n "^from dev_org\.\|^import dev_org\." ` on the module's files.
   An import under `if TYPE_CHECKING:` does not count; the measure leaves
   it out too.
3. The **closing import** is the arrow with the fewest names behind it,
   usually one function, constant or class. That arrow is the one to cut.
   When two arrows tie, cut the one that points from the lower layer to the
   higher (the rank table in `src/dev_org/core/observe/quality/quality/profile.py`).

## 2. Choose the move

Ask one question of the names behind the closing import: do they depend
on anything in the module they live in?

- **No, they stand alone** (a constant, a small dataclass, a pure
  function, an exception class): **move the shared part down.** Put them
  in a module both sides may import, the lower one or a new small file in
  the lower layer named for what it holds (`labels.py`, not `common.py`).
  Both modules import it from there.
- **Yes, they need the higher module's state or other code**: **invert
  the import.** The lower module stops importing the higher one. Instead
  it takes what it needs as an argument: a function, a value, or an object
  that matches a protocol the lower module defines. The higher module,
  which already imports the lower, passes it in.
- **Both modules use each other throughout**, with many names on every
  arrow: they are one job split badly. Stop and use the
  [splitting skill](../dev-org-responsibility-split/SKILL.md) instead;
  say so in the issue.

Prefer moving down: it adds no indirection. Inversion is for when the
shared part cannot leave its module without dragging the rest along.

## 3. Make the move without changing behaviour

One cycle per pull request.

- **Moving down:** cut the names from their old file and paste them
  unchanged into the new place. Update every caller to import from the new
  place in the same pull request. Leave no re-export behind unless a caller
  outside the layer would break; then file an issue to remove it.
- **Inverting:** add one parameter to the lower function or constructor
  that receives what it used to import. Give it no default that imports
  the higher module. Update each caller to pass it. If more than one
  function needs the same thing, a protocol in the lower module is allowed,
  because those callers are its real users (specification 3.3).
- Do not move an import into a function body to hide it. A deferred
  import still couples the two modules; the measure and the reader both
  see through it.
- Keep names, signatures (other than the new parameter) and behaviour as
  they were. A rename or a fix is a separate pull request.
- Update each touched folder's `AGENTS.md` if a file was added, and its
  declared imports if the folder declares them.

## 4. Show it worked

In the pull request:

- The tests that passed before pass unchanged, and
  `uv run pytest tests/test_architecture.py` is green.
- `module_cycles` from `uv run dev-org quality --json` before and after.
  The broken cycle is gone and no new cycle appeared. A move that only
  shortens the cycle, or makes a new one, moved the wrong names.
- The module records of the cycle's members show `"in_cycle": false`,
  and their `upward_imports` did not rise.

## Do not

- Merge the two modules to make the cycle disappear. That hides two jobs
  in one file.
- Break a cycle with `importlib`, a string import, or a global registry
  filled at start-up. The dependency is still there, only invisible.
- Add a protocol with a single caller to break the cycle when moving the
  shared part down would do.
- Break two cycles in one pull request. Each must be checkable alone.
