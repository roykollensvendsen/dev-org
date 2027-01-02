# The code-quality measure

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What it is for

This folder grades every module, layer and the whole system for code quality, keeps the history of those grades, and turns the worst finding into a cleanup issue. Its numbers decide whether a change is refused and which cleanup comes next, so the measure, the history and the grooming all live here.

## What is here

- `__init__.py`: names the parts and the folder's job; callers import what they need from its own file.
- `profile.py`: the layers, ranks, limits and grade cuts a measurement reads.
- `measure.py`: reads source facts and turns them into a quality document.
- `ratchet.py`: compares a change's measurement with main's, names each measure that rose and what caused it, and words the refusal.
- `ci_coverage.py`: fills a measured document's coverage from the per-module figures CI kept, or says why it stays empty.
- `functions.py`: the most complex, the longest and the widest functions, for the Complexity view.
- `history.py`: the small per-module history, thinned to the last commit of each old day.
- `project_store.py`: where another project's documents and history are kept, apart from dev-org's.
- `folder_size.py`: how many entries each source folder holds and may hold, and which folders an issue's files sit in that are full.
- `upward.py`: lists each import that points up a layer, by file and line.
- `moved_upward.py`: the upward imports a `dev-org move` created in the files it changed.
- `shortcuts.py`: lists each import from an interface straight into an adapter, past the core.
- `paths.py`: the imports that break the profile's allowed paths between layers, and the pull request's warning about new ones.
- `sublevels.py`: the sub-levels inside one layer, and its imports that point up the module map's order.
- `diagram.py`: draws the layers, their packages and the imports between them, rule breaks apart, as a Mermaid page.
- `stability.py`: how stable and abstract each module is, and which much used modules also change often.
- `propagation.py`: how many modules each module depends on, and the propagation cost the system's coupling grade comes from.
- `unreached.py`: the source files that no entry file reaches by its imports, a warning count that has no grade.
- `module_folders.py`: whether each module's folder holds its own tests, rules page, docs and agent file, and the share of test files inside module folders, tests of the test setup left out.
- `edges.py`: the import edges whose removal alone lowers propagation cost most, and the names that cross each.
- `trial.py`: tries a named change on the import graph (cut an import, join or divide modules) and says what it would cause, changing no file.
- `jobs.py`: how many jobs a module seems to do, by imports, changes and shared variables.
- `deliveries.py`: what the deliveries that touched each module went through, from the trace.
- `self_reviews.py`: how the deliveries' self-reviews of the last 14 days ended, from the trace.
- `delivery_effect.py`: for the whole system, modules touched, first CI red and attempts per merged delivery, this week and last.
- `groom.py`: files and closes the cleanup issues from the worst graded finding.

## How a measurement becomes a grade and a history

1. An adapter of `agents` reads each file and gives language facts; `measure.py` tallies functions, sizes, imports and coverage into one document of modules, layers and the system.
2. Each measure is graded A to E against `profile.py`'s cuts; the overall grade is their mean, unmeasured ones left out. `history.py` keeps a small record of each commit, `keep_document` the newest documents; `groom.py` files a cleanup issue for the worst graded measure.

## Steps for adding a measure

1. A new fact about source code is a field of `FileFacts` in `model/contracts/adapter_contracts/language.py`, `None` when not counted. `agents/quality_python/` fills it in.
2. Work the measure out in a file of its own, `None` when not measured, never 0; add it to the rows: `_document` for modules, `_layers` and `_system` for the rest.
3. To grade it, add its cuts to `_CLEAN_CUTS` in `profile.py` and its letter to `_grades`; for cleanup issues, to `_FIELDS`, `_SKILLS` and `_WORDS` in `groom.py`.
4. Only a count that may never rise goes in `RATCHET_MEASURES` in `ratchet.py`: CI then refuses each rise. Test it on a small source tree in `src/dev_org/entries/tui/tests/test_quality_measures.py`.

## What it may use

Only what `uses` in `module.toml` lists, the file that also names this page as the folder's guide: the agents' engine contract, the runner to read git, and the folder names in `foundation/state/forms.py`. Never any other core module; `tests/test_architecture.py` refuses such an import.

## Skills it loads

- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-reduce-complexity](../../../../../../skills/dev-org-reduce-complexity/SKILL.md)
- [dev-org-responsibility-split](../../../../../../skills/dev-org-responsibility-split/SKILL.md)
- [dev-org-fix-upward-import](../../../../../../skills/dev-org-fix-upward-import/SKILL.md)
- [dev-org-break-import-cycle](../../../../../../skills/dev-org-break-import-cycle/SKILL.md)
