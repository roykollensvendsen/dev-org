# The code-quality measure

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

This folder grades every module, layer and the whole system for code quality,
keeps the history of those grades, and turns the worst finding into a cleanup
issue. Its numbers decide whether a change is refused and which cleanup comes
next, so the measure, the history and the grooming all live here.

## What is here

- `__init__.py`: names the parts and the folder's job; callers import what they need from its own file.
- `profile.py`: the layers, ranks, limits and grade cuts a measurement reads.
- `measure.py`: reads source facts and turns them into a quality document.
- `history.py`: the small per-module history, thinned to the last commit of each old day.
- `upward.py`: lists each import that points up a layer, by file and line.
- `sublevels.py`: the sub-levels inside one layer, and its imports that point up the module map's order.
- `stability.py`: how stable and abstract each module is, and where the stable-depends principle breaks,
  and which much used modules also change often.
- `jobs.py`: how many jobs a module seems to do, by imports, changes and shared variables.
- `deliveries.py`: what the deliveries that touched each module went through, from the trace.
- `groom.py`: files and closes the cleanup issues from the worst graded finding.
- `module.toml`: the module's `uses`, which only the architecture test may widen.

## How a measurement becomes a grade and a history

1. An adapter of `agents` reads each file and gives language facts (its ``uses`` are in `module.toml`).
2. `measure.py` tallies functions, sizes, imports and coverage into one document of modules, layers and the system.
3. Each measure is graded A to E against `profile.py`'s cuts; the overall grade is their mean, the worst left out when unmeasured.
4. `measure.py` appends the whole document to the history file, and `history.py` reads it back small.
5. `groom.py` takes the worst graded measure and files a cleanup issue for it, or closes one whose finding is gone.

## What it may use

Only what `uses` in `module.toml` lists: the agents' engine contract, the runner
to read git, and the folder names in `state/forms.py`. Never any other core
module; `tests/test_architecture.py` refuses such an import.

## Skills it loads

- [dev-org-architecture](../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-reduce-complexity](../../../../skills/dev-org-reduce-complexity/SKILL.md)
- [dev-org-responsibility-split](../../../../skills/dev-org-responsibility-split/SKILL.md)
- [dev-org-fix-upward-import](../../../../skills/dev-org-fix-upward-import/SKILL.md)
- [dev-org-break-import-cycle](../../../../skills/dev-org-break-import-cycle/SKILL.md)
